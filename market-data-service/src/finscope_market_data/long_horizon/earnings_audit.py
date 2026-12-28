"""Independently check all ten monthly rule scores and describe the selected securities.

Only historical estimates are read. The scalar check uses sorted values and explicit peer lists
instead of the vectorized production scores, and never uses subsequent portfolio returns.
"""
import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from math import isfinite
from pathlib import Path
from statistics import fmean, median

from ..paper import cross_experiment_archive as sealed
from . import earnings_archive as archive, earnings_inputs as inputs, earnings_signals as model
from . import earnings_study as study, income_market, income_scores, participation_archive as store

VERSION = "earnings-seats-v1"


def ranks(raw):
    values = sorted(x for x in raw if x is not None)
    if len(values) < 2:
        return [.5] * len(raw)
    return [.5 if x is None else (bisect_left(values, x) + bisect_right(values, x) - 1) / (2 * (len(values) - 1))
            for x in raw]


def changes(code, sheets):
    levels = []
    for sheet in sheets:
        row = sheet.get(code)
        if not row or any(x is None or not isfinite(x) for x in row[:3]):
            return None, None, None
        cap, ps, pe = row[:3]
        if cap <= 0 or ps <= 0 or pe == 0:
            return None, None, None
        levels.append(cap / pe)
    today, before, earliest = levels
    sales = cap / ps
    a, g = (today - 2 * before + earliest) / sales, (today - before) / sales
    return (a if abs(a) > .0005 else 0.), (g if abs(g) > .0005 else 0.), today


def estimates(codes, data, day, lag):
    anchor = data.dates.index(day) - lag
    stamps = [data.dates[anchor-n] for n in (1, 4, 7)]
    cutoff = max(d for d in data.industries if d < data.dates[anchor])
    groups = data.industries[cutoff]
    tables = [data.ratios[d] for d in stamps]
    acceleration, growth, levels = zip(*(changes(code, tables) for code in codes), strict=True)
    members = defaultdict(list)
    for j, code in enumerate(codes):
        if code in groups:
            members[groups[code]].append(j)
    industry = []
    for j, code in enumerate(codes):
        pool = members[groups.get(code)]
        other = [growth[i] for i in pool if i != j and growth[i] is not None]
        if len(other) < 10 or 2 * len(other) < len(pool) - 1:
            industry.append(None)
        else:
            industry.append(sum(1. if g > 0 else .5 if g == 0 else 0. for g in other) / len(other))
    usable = [x is not None and y is not None for x, y in zip(acceleration, industry, strict=True)]
    counts = dict(dates=stamps, vintage=cutoff, matched=sum(code in groups for code in codes),
                  valued=len(codes)-growth.count(None), peers=len(codes)-industry.count(None),
                  common=sum(usable), flat=acceleration.count(0.))
    evidence = dict(a=acceleration, g=growth, i=industry, levels=levels, common=usable,
                    group=[groups.get(code) for code in codes])
    return counts, evidence


def volume(returns, amounts):
    blocks = []
    for start in (-20, -15, -10, -5):
        total = balance = 0.
        for day in range(start, start + 5):
            change, amount = returns[day], amounts[day]
            total += amount
            balance += amount if change > 0 else -amount if change < 0 else 0.
        blocks.append(balance / total)
    return median(blocks)


def reconstruct(original, data, expected):
    frame, day = original.frame, original.audit["day"]
    codes = frame.codes.tolist()
    current, actual = estimates(codes, data, day, 0)
    delayed, late = estimates(codes, data, day, 1)
    a, g, industry = (ranks(actual[k]) for k in ("a", "g", "i"))
    lag_a, lag_i = ranks(late["a"]), ranks(late["i"])
    v = ranks([volume(r, t) for r, t in zip(frame.returns.T.tolist(), frame.amounts.T.tolist(), strict=True)])
    base = original.scores[model.BASE].tolist()
    scores = {k: [] for k in model.RULES}
    stale = inputs.expired(day, current["vintage"])
    for j, b in enumerate(base):
        acceleration, peer = 2*b + a[j], industry[j]
        dual = acceleration + peer
        row = (dual, b, acceleration, 2*b + peer, 2*b + g[j] + peer, 2*b + lag_a[j] + lag_i[j],
               acceleration if stale else dual, a[j] + peer, 2*b + v[j], dual + v[j])
        for rule, value in zip(model.RULES, row, strict=True):
            scores[rule].append(value)
    material = dict(codes=codes, common=actual["common"], scores=scores)
    if (sealed.digest(material) != expected["digest"] or current != expected["current"]
            or delayed != expected["delayed"] or expected["day"] != day or stale != expected["stale"]):
        raise ValueError(f"{day} 逐股复核与原始盈利分数或样本不符")
    return actual


def seats(indices, values):
    sectors = Counter(values["group"][j] for j in indices if values["group"][j])
    breadth = [values["i"][j] for j in indices if values["i"][j] is not None]
    known = [j for j in indices if values["g"][j] is not None]
    fast = [j for j in known if values["a"][j] > 0]
    return dict(size=len(indices), common=sum(values["common"][j] for j in indices), valued=len(known),
                rising=sum(values["g"][j] > 0 for j in known), losses=sum(values["levels"][j] < 0 for j in known),
                fast=len(fast), fallingFast=sum(values["g"][j] < 0 for j in fast),
                peers=len(breadth), meanPeer=fmean(breadth) if breadth else None,
                industries=len(sectors), largest=max(sectors.values(), default=0))


def selections(original, data, expected, targets):
    values = reconstruct(original, data, expected)
    ids = {code: j for j, code in enumerate(original.frame.codes)}
    rows = {}
    for key in (model.PRIMARY, model.BASE):
        names = targets[key]["targets"]
        if (targets[key]["day"] != expected["day"] or not 0 < len(names) <= 20
                or len(set(names)) != len(names) or not set(names) <= ids.keys()):
            raise ValueError("盈利研究当月目标与股票池错位")
        rows[key] = seats([ids[code] for code in names], values)
    overlap = len(set(targets[model.PRIMARY]["targets"]) & set(targets[model.BASE]["targets"]))
    return dict(day=expected["day"], overlap=overlap, **rows)


def identity(item):
    return dict(version=VERSION, study=item["digest"])


def run(root, *, check_only=False):
    current = store.parent(root)
    data, manifest = inputs.load(root, current)
    item = archive.read(root, current, manifest)
    if not item:
        raise ValueError("需先复验盈利扩散账本")
    result, history = {}, None
    for name in model.SPANS:
        raw, _ = income_market.history(root) if name == "middle" else income_market.latest(root)
        tape = study.prepare(root, raw, name)
        del raw
        part = item["result"][name]
        if sealed.digest(tape.sources) != part["sourceDigest"]:
            raise ValueError("盈利目标核查来源变化")
        history = income_scores.history(tape, history)
        frames = income_scores.frames(tape, history, name)
        full = store.unpack(archive.folder(root), part["trials"][0]["proof"])
        dual, base = (full[k]["base"]["selections"] for k in (model.PRIMARY, model.BASE))
        del full
        result[name] = [selections(original, data, expected, {model.PRIMARY: a, model.BASE: b})
                        for original, expected, a, b in zip(frames.values(), part["signals"], dual, base, strict=True)]
        print(name, len(result[name]), "个信号逐股复核通过", flush=True)
        del frames, tape
    saved = store.finish(archive.folder(root) / "seats.json", identity(item), result, check_only)
    print(saved["digest"])
    return saved


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="用逐股计算复核所有盈利组合，并归纳主组与原组的目标证券")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.root, check_only=args.verify)
