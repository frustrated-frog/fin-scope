"""Build older market snapshots without projecting today's list or future disclosures backwards."""
from collections import defaultdict

import numpy as np

from ..paper import cross_experiment_archive as sealed
from . import early_protocol as spec, early_sources, market, quality_order, quality_scores, starts

RESUMPTION = "2021-10-25"


def reference(code, days, raw, *, distributions=early_sources.CASH):
    """Fund prices are raw. Reinvest ex distributions, carry the split halt and double units once."""
    result = np.full(len(days), np.nan)
    previous = level = None
    for i, day in enumerate(days):
        if code == "512890" and day < "2019-01-18":
            continue
        if code == "512890" and day == early_sources.SUSPENSION:
            if day in raw or previous is None:
                raise ValueError("低波基金停牌日期或前价不符")
            result[i] = level
            continue
        price = raw[day]
        if previous is None:
            level = price
        else:
            cash = distributions.get(code, {}).get(day, 0.)
            units = 2 if code == "512890" and day == RESUMPTION else 1
            growth = price * units / (previous - cash)
            if not .89 <= growth <= 1.11:
                raise ValueError(f"{code} {day} 基准存在异常收益")
            level *= growth
        result[i] = level
        previous = price
    return result


def build(item, bars, data, sources):
    days = tuple(spec.sessions())
    codes = tuple(item["result"]["codes"])
    if bars.shape != (len(days), len(codes)):
        raise ValueError("早期行情维度错误")
    refs = {code: reference(code, days, data["reference", code]) for code in early_sources.CODES}
    actions = defaultdict(list)
    for year in range(2018, 2022):
        for terms in data["actions", str(year)]:
            actions[terms["ex"], terms["code"]].append(terms)
    valuations = {day: {c: (v[2], v[4]) for c, v in data["valuation", day].items()} for day in spec.months()}
    proof = dict(prices=item["digest"], inputs=sources, cash=early_sources.CASH, resumption=RESUMPTION)
    tape = market.Tape(days, codes, bars, refs["000300"], refs["510300"], dict(actions), valuations, proof)
    return tape, refs


def snapshot(tape, data, i, months):
    frame, prices, base = starts.monthly_scores(tape, i)
    day = tape.days[i]
    if len(frame.codes) < 100:
        raise ValueError(f"{day} 可交易样本过少")
    scores = {k: base[k] for k in spec.VALUE_RULES}
    values = tape.valuations[day]
    pe = sum(bool(values.get(c, (None, None))[0]) for c in frame.codes)
    pb = sum((values.get(c, (None, None))[1] or 0) > 0 for c in frame.codes)
    evidence = dict(codes=frame.codes.tolist(), scores={k: v.tolist() for k, v in scores.items()})
    audit = dict(day=day, eligible=len(frame.codes), pe=pe, pb=pb, scoreDigest=sealed.digest(evidence))
    if not months:
        return quality_scores.Section(frame, prices, scores, frozenset(), audit)
    full = quality_scores.section(tape, i, data, months)
    extra = quality_order.section(tape, i, data, months, full.audit)
    scores.update(REPORT=full.scores["REPORT"], LOCK=extra.scores["LOCK"], CASH_VETO=extra.scores["CASH_VETO"])
    audit.update(reports=full.audit, order=extra.audit)
    return quality_scores.Section(frame, prices, scores, full.available, audit, extra.pools)


def frames(tape, data):
    grid = spec.snapshots()
    result = {}
    for day in spec.months():
        i = tape.days.index(day)
        result[i] = snapshot(tape, data, i, grid.get(day))
    return result
