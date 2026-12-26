"""Align price histories at the two fixed joins. Only rolling inputs cross a cash restart."""
from collections import defaultdict
from dataclasses import replace

import numpy as np

from ..paper import cross_experiment_archive as sealed
from . import cash_notices, early_market, early_repair, early_review, early_sources
from . import income_prices, income_protocol as spec, income_sources as sources, market, protocol
from . import quality_review, results, style_funds


def joined(first, left, later, right):
    codes = tuple(sorted(set(first) | set(later)))
    positions = {c: j for j, c in enumerate(codes)}
    bars = np.zeros((len(left) + len(right), len(codes)), dtype=left.dtype)
    for j, c in enumerate(first):
        bars[:len(left), positions[c]] = left[:, j]
    for j, c in enumerate(later):
        bars[len(left):, positions[c]] = right[:, j]
    return codes, bars


def references(days, data, early):
    output = {}
    for code in early_sources.CODES:
        head = data.get(("reference", code), {})
        tail = early["reference", code]
        if any(head[d] != tail[d] for d in head.keys() & tail.keys()):
            raise ValueError(f"{code} 两段参照原价有差异")
        start = 0 if code == "000300" else days.index(spec.SPANS["past"][0])
        cash = {code: {**sources.CASH.get(code, {}), **early_sources.CASH.get(code, {})}}
        values = early_market.reference(code, days[start:], {**head, **tail}, distributions=cash)
        output[code] = np.r_[np.full(start, np.nan), values]
    return output


def history(root):
    old, left = income_prices.load(root)
    days = old["result"]["days"]
    inputs, proofs = sources.load(root, days)
    if proofs != old["result"]["sources"]:
        raise ValueError("早期分配和基准已变化")
    repaired, panel = early_repair.load(root)
    early, files = early_sources.load(root)
    tape, _ = early_market.build(repaired, panel, early, files)
    tape, limits = early_review.corrected(root, tape)
    del panel
    first = tape.days.index(spec.LAST) + 1
    if days[-first:] != list(tape.days[:first]):
        raise ValueError("2017 年日历不一致")
    timeline = (*days, *tape.days[first:])
    codes, bars = joined(old["result"]["codes"], left, tape.codes, tape.bars[first:])
    actions = defaultdict(list, tape.actions)
    for year in range(2010, 2018):
        for t in inputs["actions", str(year)]:
            actions[t["ex"], t["code"]].append(t)
    refs = references(timeline, inputs, early)
    stamps = dict(old=old["digest"], prior=repaired["digest"], inputs=proofs, early=files,
                  cash=sources.CASH, limits=sealed.digest(limits), references=sealed.digest(early_sources.CASH))
    return market.Tape(timeline, codes, bars, refs["000300"], refs["510300"], dict(actions), {}, stamps), refs


def normalize(tape):
    """Preserve custody across the 2025-02-17 identifier change. Never merge simultaneous quotes."""
    codes = list(tape.codes)
    bars = tape.bars
    for older, newer in early_repair.ALIASES.items():
        if older not in codes:
            continue
        i = codes.index(older)
        if newer not in codes:
            codes[i] = newer
            continue
        j = codes.index(newer)
        before, after = bars["close"][:, i] > 0, bars["close"][:, j] > 0
        if (before & after).any():
            raise ValueError("历史更名证券报价冲突")
        merged = bars[:, j].copy()
        merged[before] = bars[before, i]
        bars = np.delete(bars, i, axis=1)
        codes.pop(i)
        bars[:, codes.index(newer)] = merged
    actions = defaultdict(list)
    for (day, code), rows in tape.actions.items():
        translated = early_repair.ALIASES.get(code, code)
        if (day, translated) in actions:
            raise ValueError("历史更名证券分配冲突")
        actions[day, translated].extend(rows)
    return replace(tape, codes=tuple(codes), bars=bars, actions=dict(actions),
                   sources=dict(tape.sources, aliases=early_repair.ALIASES))


def latest(root):
    original = results.read(root)
    funds = style_funds.read(root, protocol.END, original)
    reviewed = results.read(root, reviewed=True)
    inputs = market.load(root, protocol.END)
    corrected = cash_notices.corrected(inputs)
    if sealed.digest(corrected.sources) != reviewed["study"]["coverage"]["inputDigest"]:
        raise ValueError("近五年通达信数据或公司分配变化")
    tape = cash_notices.corrected(inputs, (*cash_notices.NOTICES, *quality_review.NOTICES))
    dates = original["study"]["dates"]
    first = tape.days.index(protocol.FIRST_SIGNAL)
    if list(tape.days[first:]) != dates:
        raise ValueError("近五年基准日历与原始资料不符")
    refs = {"000300": tape.index, "510300": tape.passive}
    for code, series in funds["curves"].items():
        if len(series) != len(dates):
            raise ValueError("风格参照期限不一致")
        refs[code] = np.r_[np.full(first, np.nan), series]
    return normalize(tape), refs
