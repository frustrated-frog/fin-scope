"""Freeze investable daily hypotheses as standalone programs for the existing research sandbox."""
from inspect import getsource
from statistics import median

from .cross_protocol import DynamicProgram
from .cross_universe import UniverseScreen


def _portfolio(ctx, entries, keep, *, diversify=False):
    held = ctx["positionDetails"]
    rows = ctx["rows"]
    chosen = []
    sectors = set()
    for code in sorted(held):
        position = held[code]
        if position["stale"] or keep(position, rows.get(code)):
            chosen.append(code)
            sectors.add(rows.get(code, {}).get("industry"))
    for score, code in sorted(entries, key=lambda pair: (-pair[0], pair[1])):
        if len(chosen) >= 3:
            break
        price = ctx["rawCloses"].get(code)
        if code in held or not price or price <= 0:
            continue
        cost = price * (200 if code.startswith(("688", "689")) else 100) * 1.0005
        if cost + max(5., cost * .0003) > .30 * ctx["equity"]:
            continue
        industry = rows[code].get("industry")
        if diversify and industry in sectors:
            continue
        chosen.append(code)
        sectors.add(industry)
    return dict(ranked=chosen, slots=3, exposure=.90, maxWeight=.30, rebalanceBand=.05)


def _leader(ctx):
    groups = {}
    for code, row in ctx["rows"].items():
        sector = row["industry"]
        change = row["relative_momentum_20"]
        if sector and sector not in ("未知", "未分类") and change is not None:
            groups.setdefault(sector, {})[code] = change
    entries = []
    for group in groups.values():
        if len(group) < 6:
            continue
        for code, change in group.items():
            row = ctx["rows"][code]
            if change <= 0 or row["return_1"] is None or abs(row["return_1"]) >= .07:
                continue
            if row["momentum_60"] is None or row["momentum_60"] <= 0:
                continue
            peers = [v for c, v in group.items() if c != code]
            if change <= median(peers):
                continue
            if not ctx["control"] and (median(peers) <= .03 or sum(v > 0 for v in peers) < .6 * len(peers)):
                continue
            risk = row["volatility_20"]
            if risk is not None and risk > 0:
                entries.append((change / max(.01, risk), code))

    def keep(pos, row):
        return (pos["holdingCalendarDays"] < 21 and pos["price"] > .92 * pos["averageCost"]
                and row and (row["relative_momentum_20"] or 0) > 0 and (row["momentum_5"] or 0) > -.05)

    return _portfolio(ctx, entries, keep, diversify=True)


def _recovery(ctx):
    entries = []
    for code, row in ctx["rows"].items():
        trend, week, today = row["momentum_60"], row["momentum_5"], row["return_1"]
        ratio, risk = row["amount_ratio_20"], row["volatility_20"]
        if None in (trend, week, today, ratio, risk) or trend < .10 or not -.07 < today < .04:
            continue
        retracement = (1 + week) / (1 + today) - 1
        if not -.10 <= retracement <= -.03 or not 0 < ratio <= 1.2:
            continue
        if ctx["control"] or today > 0:
            entries.append((trend / max(.01, risk), code))

    def keep(pos, row):
        return (pos["holdingCalendarDays"] < 10 and .94 * pos["averageCost"] < pos["price"]
                < 1.10 * pos["averageCost"] and row and (row["momentum_60"] or 0) > 0)

    return _portfolio(ctx, entries, keep)


def _disclosure(ctx):
    entries = []
    for code, row in ctx["rows"].items():
        age, profit, sales = row["filing_age"], row["earnings_yoy"], row["revenue"]
        pe, roe, week = row["pe"], row["roe"], row["momentum_5"]
        if None in (age, profit, sales, pe, roe, week) or not 0 <= age <= 14:
            continue
        if not (pe > 0 and roe > 0 and sales > 0 and profit > 0 and -.05 <= week <= .08):
            continue
        # Test growth beyond revenue expansion. Never infer a consensus forecast.
        score = min(sales, .5)
        if not ctx["control"]:
            score += max(-.5, min(.5, profit - sales))
        entries.append((score, code))

    def keep(pos, row):
        return pos["holdingCalendarDays"] < 28 and pos["price"] > .92 * pos["averageCost"]

    return _portfolio(ctx, entries, keep)


def _program(signal, family, name, hypothesis, method, adaptation, control, start, holdout):
    code = "from statistics import median\n\n" + getsource(_portfolio) + "\n\n" + getsource(signal).replace(
        "def " + signal.__name__ + "(", "def decide(", 1
    )
    screen = UniverseScreen(filters=[dict(field="avg_amount_20", minimum=50_000_000, maximum=None)],
                            rankBy="avg_amount_20", descending=True, count=800)
    return DynamicProgram(family=family, name=name, hypothesis=hypothesis, originalMethod=method,
                          adaptation=adaptation, controlDescription=control, cadence="DAILY", start=start,
                          holdoutDays=holdout, code=code, screen=screen,
                          falsifier="若留出期扣费未领先同本金对照，或未跑赢沪深300，暂不采用。")


def candidates():
    return {
        "leader": _program(
            _leader, "RESIDUAL", "强势行业 · 同行扩散与龙头趋势",
            "行业多数同行同步上涨时，个股的风险调整动量更可能持续。",
            "借鉴行业动量，按当日可得行业剔除自身，至少五家同行。",
            "同行20日中位涨幅超3%且六成上涨，每行业一席。五日跌幅达5%或趋势破坏退出，最长21自然日。",
            "取消同行普涨要求，保留个股强于行业中位数及相同风控。", "2026-09-28", 18),
        "recovery": _program(
            _recovery, "LOW_RISK", "中期强势 · 缩量回调后收涨",
            "两个月以上的上涨趋势出现短期回调后，等待收涨能减少下跌中的过早入场。",
            "借鉴短期反转，将回撤窗口与确认日分开，避免当日反弹冲淡此前跌幅。",
            "60日上涨至少10%，前四日跌3%至10%，当日成交额比不高于1.2且收涨。亏6%、赚10%或满10自然日退出。",
            "同一回调区间与量能约束，取消当日收涨要求。", "2026-01-05", 60),
        "disclosure": _program(
            _disclosure, "DISCLOSURE", "财报后漂移 · 利润与收入增速差",
            "盈利与营收同步增长、利润增速更快的股票可能在披露后继续获得重估。",
            "借鉴公告后漂移，用已披露的利润和收入同比增速差代理经营改善，未使用分析师预期。",
            "仅在生效后14自然日内开仓，剔除短期剧烈涨跌。增速差截尾至正负50个百分点，持有至28自然日或亏8%。",
            "按相同样本的营收增速排序，保留截尾、持仓与退出规则。", "2026-01-05", 60),
    }


def buffered(parent):
    """Keep the parent's main decisions as the control, including its lot check."""
    source = parent.code.replace("def decide(ctx):", "def _parent(ctx):", 1)
    if source == parent.code:
        raise ValueError("原研究缺少 decide(ctx) 入口")
    code = source + """

def decide(ctx):
    plan = _parent(dict(ctx, control=False))
    if plan and not ctx["control"]:
        plan["bufferWeakAdditions"] = True
    return plan
"""
    return DynamicProgram.model_validate(dict(
        parent.model_dump(), code=code, name=parent.name[:60] + " · 弱市新增预算",
        hypothesis="弱市减少新开仓和加仓金额，降低建仓后持续亏损对权益的拖累。",
        originalMethod=parent.adaptation,
        adaptation="沪深300近20日下跌且同期上涨占比不足一半时，新增预算保留75%。指数和多数股票当日同时收涨时恢复。存量减仓与退出不变。",
        controlDescription="相同本金重跑原主策略，保留单席整手检查，按原预算执行。",
        falsifier="若扣费后落后原主策略或回撤扩大，则不采用。原检验段已用于比较方案，仍需后续独立模拟。"
    ))
