"""Unlevered, monthly market volatility budget on the fixed overnight and dividend scores (caf99198)."""
from math import sqrt

import numpy as np

from ..paper import cross_experiment_archive as sealed
from . import earnings_issues, factor_replay, income_protocol, path_scores, signals, statistics

VERSION = "overnight-budget-v1"
MAIN, BASE, ORIGINAL = "RISK_PATH", income_protocol.PRIMARY, "OVERNIGHT"
RULES = (MAIN, BASE, ORIGINAL, "RISK_BASE", "FIXED", "LAG_RISK")
LENGTH, TARGET, YEAR = 20, .18, 252
FIXED, HAIRCUT = .75, .20


def budget(levels):
    levels = np.asarray(levels, dtype=float)
    if levels.shape != (LENGTH + 1,) or not (np.isfinite(levels) & (levels > 0)).all():
        raise ValueError("仓位计算需要连续二十一个指数收盘")
    changes = levels[1:] / levels[:-1] - 1
    risk = float(changes.std(ddof=1) * sqrt(YEAR))
    if not np.isfinite(risk):
        raise ValueError("指数波动率无效")
    return risk, TARGET / risk if risk > TARGET else 1.


def section(sample, data, levels):
    day = sample.audit["day"]
    sigma, scale = budget(levels)
    ranks, common, _, late = path_scores.factors(sample.original.frame.codes, data, day, 2)
    if late != sample.audit["late"]:
        raise ValueError("滞后行情月份与原实验不一致")
    base, overnight = sample.scores[BASE], sample.scores[ORIGINAL]
    delayed = (3 * base + ranks[1]) / 4
    scores = {MAIN: overnight, BASE: base, ORIGINAL: overnight, "RISK_BASE": base, "FIXED": overnight,
              "LAG_RISK": delayed}
    pools = dict.fromkeys((MAIN, ORIGINAL, "FIXED"), sample.pools[ORIGINAL])
    pools["LAG_RISK"] = common
    weights = dict.fromkeys(RULES, signals.WEIGHT * scale)
    weights.update({BASE: signals.WEIGHT, ORIGINAL: signals.WEIGHT, "FIXED": signals.WEIGHT * FIXED})
    proof = [sample.audit["scoreDigest"], weights, delayed.tolist(), sorted(common)]
    audit = dict(day=day, volatility=sigma, scale=scale, scoreDigest=sealed.digest(proof))
    return factor_replay.Section(sample.original, scores, pools, audit, weights=weights)


def adjust(tape, samples, data):
    result = {}
    for i, sample in samples.items():
        if i < LENGTH or sample.audit["day"] != tape.days[i]:
            raise ValueError("波动率窗口起点不足或月末不符")
        result[i] = section(sample, data, tape.index[i-LENGTH:i+1])
    return result


def illiquid(row, orders, bars, columns):
    """Infer held unquoted value from account assets less every tradable close. No resumption prices."""
    positions = earnings_issues.holdings(orders, row["day"])
    market = row["equity"] - row["cash"] - row["receivable"]
    liquid, missing = 0., 0
    for code, size in positions.items():
        quote = bars[columns[code]]
        if quote["volume"] > 0 and quote["close"] > 0:
            liquid += size * quote["close"]
        else:
            missing += 1
    if len(positions) != row["holdings"] or missing != row["stale"] or liquid > market + .011:
        raise ValueError("停牌估值与账户日期、持股或现金不一致")
    return max(0., market - liquid)


def stress(book, tape, days, columns):
    nav, exposure, count = [book["capital"]], 0., 0
    for row in book["curve"]:
        value = row["equity"]
        if row.get("stale"):
            amount = illiquid(row, book["orders"], tape.bars[days[row["day"]]], columns)
            exposure = max(exposure, amount / value)
            value -= HAIRCUT * amount
            count += 1
        nav.append(value)
    return dict(days=count, peak=exposure, drawdown=statistics.drawdown(nav))
