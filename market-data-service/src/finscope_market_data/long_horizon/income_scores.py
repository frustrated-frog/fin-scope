"""Dated cash per current share and market-adjusted monthly strength, with fixed ablations."""
from collections import defaultdict
from dataclasses import dataclass

import numpy as np

from ..paper import cross_experiment_archive as sealed
from . import early_repair, income_protocol as spec, quality_scores, signals


@dataclass(frozen=True)
class History:
    months: tuple[str, ...]
    index: np.ndarray
    stocks: np.ndarray
    columns: dict
    actions: dict


def canonical(code):
    return early_repair.ALIASES.get(code, code)


def monthly(bars):
    traded = (bars["volume"] > 0) & (bars["close"] > 0)
    observed = traded & (bars["previous"] > 0)
    change = np.divide(bars["close"], bars["previous"], out=np.ones(traded.shape), where=observed)
    result = change.prod(axis=0) - 1.
    result[~observed.any(axis=0) | (traded & ~observed).any(axis=0)] = np.nan
    return result


def history(tape, prior=None):
    """Start on a prior month close, never reuse a holding or count an overlapping month twice."""
    if prior is None:
        anchor = next(i for i in range(len(tape.days) - 1) if tape.days[i][:7] != tape.days[i+1][:7])
    else:
        anchor = tape.days.index(prior.months[-1])
    stops = [i for i in range(anchor + 1, len(tape.days) - 1) if tape.days[i][:7] != tape.days[i + 1][:7]]
    if tape.days[-1] == spec.SPANS["middle"][1]:
        stops.append(len(tape.days) - 1)
    names = sorted(set(map(canonical, tape.codes)) | (set(prior.columns) if prior else set()))
    columns = {c: j for j, c in enumerate(names)}
    offsets = np.array([columns[canonical(c)] for c in tape.codes])
    start = len(prior.months) if prior else 0
    stocks = np.full((start + len(stops), len(names)), np.nan)
    index = np.zeros(len(stocks))
    actions = defaultdict(list)
    if prior:
        stocks[:start, [columns[k] for k in prior.columns]] = prior.stocks
        index[:start] = prior.index
        actions.update({c: list(v) for c, v in prior.actions.items()})
    for i, b in enumerate(stops, start):
        a = anchor if i == start else stops[i - start - 1]
        index[i] = tape.index[b] / tape.index[a] - 1.
        values = monthly(tape.bars[a+1:b+1])
        keep = np.isfinite(values)
        if len(np.unique(offsets[keep])) != keep.sum():
            raise ValueError("同一证券两个代码在同月均有交易，需单独核对")
        stocks[i, offsets[keep]] = values[keep]
    for (day, code), terms in tape.actions.items():
        if not prior or day > prior.months[-1]:
            actions[canonical(code)].extend(terms)
    for entries in actions.values():
        entries.sort(key=lambda t: t["ex"])
    dates = (prior.months if prior else ()) + tuple(tape.days[i] for i in stops)
    return History(dates, index, stocks, columns, dict(actions))


def payout(terms, day):
    """Three prior complete ex years, adjusted only for known bonus shares through the signal close."""
    year = int(day[:4])
    paid = [0., 0., 0.]
    factor = 1.
    for row in reversed(terms):
        ex = row["ex"]
        if ex > day:
            continue
        age = year - int(ex[:4])
        if age > 3:
            break
        if not row["verified"] or not row["notice"] or not row["notice"] <= row["record"] < ex:
            return None
        factor *= 1. + row["shares"]
        if age:
            paid[age - 1] += row["cash"] / factor
    return sum(paid) / 3. if min(paid) > 0 else 0.


def scaled(values):
    past = values[-12:-1]
    volatility = past.std(axis=0, ddof=1)
    return np.divide(past.mean(axis=0), volatility, out=np.full(len(volatility), np.nan),
                     where=volatility > 1e-12)


def strength(stock, index):
    """36 months with an intercept. Score 11 prior residuals, excluding the most recent month."""
    if len(index) != 36 or stock.shape[0] != 36 or not np.isfinite(stock).all() or not np.isfinite(index).all():
        raise ValueError("价格强度需要完整的 36 个月")
    x = index - index.mean()
    y = stock - stock.mean(axis=0)
    denominator = (x * x).sum()
    if denominator <= 1e-12:
        raise ValueError("缺少可估算市场暴露的历史")
    beta = (x[:, None] * y).sum(axis=0) / denominator
    return scaled(y - x[:, None] * beta), scaled(stock)


def section(tape, i, series):
    day = tape.days[i]
    end = series.months.index(day) + 1
    if end < 36:
        raise ValueError("信号前预热不足 36 个月")
    initial = signals.sample(tape, i)
    columns = [series.columns[canonical(c)] for c in initial.codes]
    history = series.stocks[end-36:end, columns]
    keep = np.isfinite(history).all(axis=0)
    frame = signals.Sample(initial.codes[keep], initial.prices[keep], initial.returns[:, keep],
                           initial.amounts[:, keep], initial.average[keep])
    if len(frame.codes) < 100:
        raise ValueError(f"{day} 完整样本少于 100 只，停止评估")
    adjusted, raw = strength(history[:, keep], series.index[end-36:end])
    paid = [payout(series.actions.get(canonical(c), ()), day) for c in frame.codes]
    cash = np.array([v or 0. for v in paid]) / frame.prices
    quiet = signals.scores(frame, {})["L1"]
    div, residual, price = map(signals.percentile, (cash, adjusted, raw))
    scores = dict(BALANCED=(quiet + div + residual) / 3, INCOME=(quiet + div) / 2,
                  STRENGTH=(quiet + residual) / 2, RAW=(quiet + div + price) / 3, QUIET=quiet)
    proof = dict(codes=frame.codes.tolist(), scores={k: v.tolist() for k, v in scores.items()})
    audit = dict(day=day, eligible=len(initial.codes), complete=len(frame.codes), missing=paid.count(None),
                 payers=int((cash > 0).sum()), market60=float(tape.index[i] / tape.index[i-60] - 1),
                 scoreDigest=sealed.digest(proof))
    prices = dict(zip(proof["codes"], frame.prices.tolist(), strict=True))
    return quality_scores.Section(frame, prices, scores, frozenset(frame.codes[cash > 0].tolist()), audit)


def frames(tape, series, name):
    start, end, _, _ = spec.SPANS[name]
    return {i: section(tape, i, series) for i, day in enumerate(tape.days[:-1])
            if start <= day < end and day[:7] != tape.days[i+1][:7]}
