"""Relative winning days and overnight weakness. Protocol 2e058cc5, no fitted parameters."""
from dataclasses import dataclass

import numpy as np

from ..paper import cross_experiment_archive as sealed
from . import earnings_inputs, factor_replay, income_protocol, income_scores, signals

VERSION = "steady-path-v1"
MAIN = "STEADY_PATH"
BASE = income_protocol.PRIMARY
RULES = (MAIN, BASE, "COMMON", "SMOOTH", "GUARD", "TOTAL", "OVERNIGHT", "LAG")
MONTHS = 11
TAIL = .10


@dataclass(frozen=True)
class History:
    months: tuple[str, ...]
    columns: dict
    days: np.ndarray
    values: np.ndarray


def month(bars, index):
    """Reduce each trade date once, leaving four numbers per security and calendar month."""
    if len(index) != len(bars) + 1 or not (np.isfinite(index) & (index > 0)).all():
        raise ValueError("跑赢频率缺少当日或前日指数")
    valid = bars["volume"] > 0
    for key in ("amount", "previous", "opening", "close"):
        values = bars[key]
        valid &= (values > 0) & np.isfinite(values)
    overnight = np.divide(bars["opening"], bars["previous"], out=np.ones(valid.shape), where=valid)
    close = np.divide(bars["close"], bars["previous"], out=np.ones(valid.shape), where=valid)
    market = (index[1:] / index[:-1])[:, None]
    wins = ((close > market) & valid).sum(axis=0) + .5 * ((close == market) & valid).sum(axis=0)
    return np.stack([valid.sum(axis=0), wins, np.log(overnight).sum(axis=0), np.log(close).sum(axis=0)])


def history(tape, series, prior=None):
    """Align by historic security identity, even if columns change across the two source tapes."""
    start = len(prior.months) if prior else 0
    months, columns = series.months, series.columns
    values = np.zeros((len(months), 4, len(columns)))
    days = np.zeros(len(months), dtype=int)
    positions = {d: i for i, d in enumerate(tape.days)}
    if prior:
        if months[:start] != prior.months:
            raise ValueError("价格路径的跨段月份不一致")
        a = positions[prior.months[-1]]
        days[:start] = prior.days
        values[:start, :, [columns[c] for c in prior.columns]] = prior.values
    else:
        a = next(i for i, day in enumerate(tape.days) if day[:7] == months[0][:7]) - 1
    offsets = np.asarray([columns[income_scores.canonical(c)] for c in tape.codes])
    index = np.asarray(tape.index, dtype=float)
    for j in range(start, len(months)):
        b = positions[months[j]]
        if a < 0 or b <= a or earnings_inputs.months_between(months[j], tape.days[a]) != 1:
            raise ValueError("价格路径月份不连续")
        block = month(tape.bars[a+1:b+1], index[a:b+1])
        keep = block[0] > 0
        mapped = offsets[keep]
        if len(np.unique(mapped)) != len(mapped):
            raise ValueError("同一证券在同月有多个可交易代码")
        values[j][:, mapped] = block[:, keep]
        days[j] = b - a
        a = b
    return History(months, columns, days, values)


def factors(codes, data, day, lag):
    if lag not in (1, 2):
        raise ValueError("价格路径只允许滞后一月或两月")
    end = data.months.index(day) + 1 - lag
    start = end - MONTHS
    if start < 0 or earnings_inputs.months_between(day, data.months[start]) != lag + MONTHS - 1:
        raise ValueError("跑赢频率不足十一整月或月份错位")
    columns = [data.columns[income_scores.canonical(c)] for c in codes]
    blocks = data.values[start:end, :, columns]
    sessions = int(data.days[start:end].sum())
    days, wins, overnight, total = blocks.sum(axis=0)
    valid = (blocks[:, 0] > 0).all(axis=0) & (days * 5 >= sessions * 4)
    count = int(valid.sum())
    if count < 100 or 2 * count < len(codes):
        raise ValueError(f"{day} 价格路径合格池不足一百只或原池一半")
    values = (wins[valid] / days[valid], overnight[valid], total[valid])
    if not np.isfinite(values).all():
        raise ValueError("价格路径分数无效")
    ranks = np.zeros((3, len(codes)))
    ranks[:, valid] = [signals.percentile(x) for x in values]
    common = frozenset(codes[valid].tolist())
    guarded = frozenset(codes[valid & (ranks[1] >= TAIL)].tolist())
    audit = dict(first=data.months[start], last=data.months[end-1], days=sessions,
                 eligible=count, excluded=count - len(guarded))
    return ranks, common, guarded, audit


def section(original, data):
    codes, day = original.frame.codes, original.audit["day"]
    base = original.scores[BASE]
    ranks, common, guarded, current = factors(codes, data, day, 1)
    late, _, delayed, lag = factors(codes, data, day, 2)
    smooth, overnight, total = (3 * base + ranks) / 4
    scores = {MAIN: smooth, BASE: base, "COMMON": base, "SMOOTH": smooth, "GUARD": base, "TOTAL": total,
              "OVERNIGHT": overnight, "LAG": (3 * base + late[0]) / 4}
    pools = {MAIN: guarded, "COMMON": common, "SMOOTH": common, "GUARD": guarded, "TOTAL": guarded,
             "OVERNIGHT": common, "LAG": delayed}
    proof = [original.audit["scoreDigest"], ranks.tolist(), late.tolist(),
             sorted(common), sorted(guarded), sorted(delayed)]
    audit = dict(day=day, universe=len(codes), current=current, late=lag, scoreDigest=sealed.digest(proof))
    return factor_replay.Section(original, scores, pools, audit)
