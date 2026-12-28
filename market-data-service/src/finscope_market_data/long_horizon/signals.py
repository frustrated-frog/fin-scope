"""Cross-sections use observations through the signal close only."""
from collections import defaultdict
from dataclasses import dataclass

import numpy as np
from scipy.stats import rankdata

from ..paper.cross_candidates import _recovery

SLOTS = 20
WEIGHT = .95 / SLOTS
BUFFER = 40
ABLATIONS = ("DOWNSIDE", "UNBUFFERED")
LEGACY = ("RECOVERY", "NO_CONFIRM")
LABELS = {
    "L1": "低下行与少跳涨", "L2": "缩量回落", "L3": "平稳趋势", "L4": "盈价与盈利能力",
    "DOWNSIDE": "仅低下行", "UNBUFFERED": "取消排名缓冲",
    "RECOVERY": "原缩量回调规则", "NO_CONFIRM": "回调不要求收涨",
}


@dataclass(frozen=True)
class Sample:
    codes: np.ndarray
    prices: np.ndarray
    returns: np.ndarray
    amounts: np.ndarray
    average: np.ndarray


def sample(tape, i):
    if i < 60:
        raise ValueError("需连续 61 个交易日")
    bars = tape.bars[i - 60:i + 1]
    active = ((bars["close"] > 0) & (bars["opening"] > 0) & (bars["volume"] > 0)
              & (bars["amount"] > 0))
    valid = active.all(axis=0) & (bars["previous"][1:] > 0).all(axis=0)
    average = bars["amount"][-20:].mean(axis=0)
    eligible = valid & ~bars["risk"][-1] & ~bars["exit"][-1] & (average >= 50_000_000)
    prices = bars["close"][-1, eligible]
    returns = bars["close"][1:, eligible] / bars["previous"][1:, eligible] - 1
    normal = np.isfinite(returns).all(axis=0) & (np.abs(returns) <= .30).all(axis=0)
    return Sample(np.asarray(tape.codes)[eligible][normal], prices[normal], returns[:, normal],
                  bars["amount"][-21:, eligible][:, normal], average[eligible][normal])


def percentile(values):
    result = np.full(len(values), .5)
    valid = np.isfinite(values)
    if valid.sum() > 1:
        result[valid] = (rankdata(values[valid], method="average") - 1) / (valid.sum() - 1)
    return result


def value_components(codes, valuations):
    ratios = [valuations.get(c, (None, None)) for c in codes]
    pe, pb = np.asarray(ratios, dtype=float).T
    use = np.isfinite(pe) & (pe != 0)
    missing = np.full(len(codes), np.nan)
    earnings = np.divide(1., pe, out=missing.copy(), where=use)
    equity = np.divide(pb, pe, out=missing.copy(), where=use & (pb > 0))
    return percentile(earnings), percentile(equity)


def value_scores(codes, valuations):
    earnings, equity = value_components(codes, valuations)
    return (earnings + equity) / 2


def scores(frame, valuations):
    r, amount = frame.returns, frame.amounts
    downside = percentile(-np.sqrt(np.mean(np.minimum(r, 0) ** 2, axis=0)))
    quiet = (2 * downside + percentile(-r[-20:].max(axis=0))) / 3
    reversal = percentile(-(1 + r[-5:]).prod(axis=0))
    fading = percentile(-amount[-5:].mean(axis=0) / amount[-20:-5].mean(axis=0))
    trend = ((1 + r[:-5]).prod(axis=0) - 1) / np.maximum(np.sqrt((r[:-5] ** 2).mean(axis=0)), 1e-8)
    return dict(L1=quiet, L2=(2 * downside + reversal + fading) / 4, L3=(quiet + percentile(trend)) / 2,
                L4=(quiet + value_scores(frame.codes, valuations)) / 2, DOWNSIDE=downside, UNBUFFERED=quiet)


def ranks(frame, score, held, *, buffered=True, eligible=None, group_limit=None):
    order = np.lexsort((frame.codes, -score)).tolist()
    if eligible is not None:
        order = [i for i in order if frame.codes[i] in eligible]
    if group_limit is not None:
        groups, limit = group_limit
        if len(groups) != len(frame.codes) or type(limit) is not int or limit < 1:
            raise ValueError("分组数量或席位上限不符")
        counts = defaultdict(int)
    keep = [i for i in order[:BUFFER] if frame.codes[i] in held] if buffered else []
    chosen, unit = [], []
    for j in keep + order:
        if j in chosen:
            continue
        if group_limit is not None and counts[groups[j]] >= limit:
            continue
        vector = frame.returns[:, j] - frame.returns[:, j].mean()
        vector /= max(float(np.linalg.norm(vector)), 1e-12)
        if sum(float(previous @ vector) > .65 for previous in unit) >= 2:
            continue
        unit.append(vector)
        chosen.append(j)
        if group_limit is not None:
            counts[groups[j]] += 1
        if len(chosen) == SLOTS:
            break
    return [str(frame.codes[i]) for i in chosen]


def strata(frame):
    """Fixed peer buckets cross boards with turnover amount quintiles and price quartiles."""
    group, buckets = {}, defaultdict(list)
    amount = np.minimum(4, (5 * percentile(frame.average)).astype(int))
    prices = np.minimum(3, (4 * percentile(frame.prices)).astype(int))
    for code, size, price in zip(frame.codes.tolist(), amount.tolist(), prices.tolist()):
        board = "STAR" if code.startswith(("688", "689")) else "GEM" if code.startswith("30") else "MAIN"
        key = board, size, price
        group[code] = key
        buckets[key].append(code)
    return group, buckets


def paired(targets, strata_today, previous, rng):
    """Retain available peers with the original parent, otherwise sample without replacement."""
    group, buckets = strata_today
    used, result = set(targets), {}
    for parent in targets:
        peer = previous.get(parent)
        if peer in group and peer not in used:
            used.add(peer)
            result[parent] = peer
    for parent in targets:
        if parent in result:
            continue
        board, size, price = group[parent]
        keys = (key for key in buckets if key[0] == board)
        for key in sorted(keys, key=lambda k: (abs(k[1] - size) + abs(k[2] - price), k)):
            peers = [code for code in buckets[key] if code not in used]
            if peers:
                result[parent] = rng.choice(peers)
                used.add(result[parent])
                break
    return result


def recovery_inputs(frame):
    """Dated features for the original daily function, including its pre-screen of 800 names."""
    order = np.lexsort((frame.codes, -frame.average))[:800]
    r = frame.returns[:, order]
    rows = zip(frame.codes[order].tolist(), ((1 + r).prod(axis=0) - 1).tolist(),
               ((1 + r[-5:]).prod(axis=0) - 1).tolist(), r[-1].tolist(),
               (frame.amounts[-1, order] / frame.amounts[:-1, order].mean(axis=0)).tolist(),
               np.sqrt((r[-20:] ** 2).mean(axis=0)).tolist())
    return dict(rows={c: dict(momentum_60=trend, momentum_5=week, return_1=today, amount_ratio_20=ratio,
                              volatility_20=risk) for c, trend, week, today, ratio, risk in rows},
                rawCloses=dict(zip(frame.codes[order].tolist(), frame.prices[order].tolist())))


def recovery(inputs, details, equity, *, control):
    return _recovery(dict(inputs, control=control, equity=equity, positionDetails=details))
