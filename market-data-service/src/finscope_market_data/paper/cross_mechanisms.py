"""Investable hypotheses with one deliberately removed condition in each control."""
from statistics import median

from .cross_candidates import _portfolio, _program


def _inflow(ctx):
    rows = ctx["rows"]
    entries = []
    for code, row in rows.items():
        flows = row.get("prior_flows")
        week, today, amount = row["momentum_5"], row["return_1"], row["avg_amount_20"]
        if not flows or len(flows) != 3 or None in (week, today, amount) or amount <= 0:
            continue
        if not -.04 <= week <= .03 or abs(today) >= .04 or sum(flows) <= 0:
            continue
        if not ctx["control"] and min(flows) <= 0:
            continue
        entries.append((sum(flows) / (3 * amount), code))

    def keep(pos, row):
        return (pos["holdingCalendarDays"] < 10 and pos["price"] > pos["averageCost"] * .93
                and pos["price"] < pos["averageCost"] * 1.12)

    return _portfolio(ctx, entries, keep)


def _rotation(ctx):
    groups = {}
    for code, row in ctx["rows"].items():
        industry = row["industry"]
        week, month = row["momentum_5"], row["relative_momentum_20"]
        ratio, risk = row["amount_ratio_20"], row["volatility_20"]
        if not industry or industry in ("未知", "未分类") or None in (week, month, ratio, risk):
            continue
        if week <= -1 or ratio <= 0 or risk <= 0:
            continue
        groups.setdefault(industry, []).append((week, (1 + month) / (1 + week) - 1, ratio, risk, code))

    entries = []
    for members in groups.values():
        if len(members) < 6:
            continue
        # Change of pace relative to the preceding three weeks of the same industry.
        speed = median([w - ((1 + previous) ** (1 / 3) - 1) for w, previous, *_ in members])
        if speed <= 0 or sum(w > 0 for w, *_ in members) < .6 * len(members):
            continue
        expansion = median([item[2] for item in members])
        if not ctx["control"] and expansion <= 1:
            continue
        for week, _, _, risk, code in members:
            if 0 < week < .10:
                entries.append(((speed, week / risk), code))
    # Preserve the sector-first ordering when the shared lot allocator sorts scalar scores.
    ordered = sorted(entries, key=lambda x: (-x[0][0], -x[0][1], x[1]))
    ranks = [(-i, code) for i, (_, code) in enumerate(ordered)]

    def keep(pos, row):
        return (pos["holdingCalendarDays"] < 14 and pos["price"] > .92 * pos["averageCost"]
                and row and (row["momentum_5"] or 0) >= -.03)

    return _portfolio(ctx, ranks, keep, diversify=True)


def _reversal(ctx):
    entries = []
    for code, row in ctx["rows"].items():
        age, profit, sales = row["filing_age"], row["earnings_yoy"], row["revenue"]
        roe, week, today = row["roe"], row["momentum_5"], row["return_1"]
        ratio, risk = row["amount_ratio_20"], row["volatility_20"]
        if None in (age, profit, sales, roe, week, today, ratio, risk):
            continue
        if not 7 <= age <= 150 or profit < 0 or sales < 0 or roe <= 0:
            continue
        if not -.05 < today < .05 or not 0 < ratio <= 1.5 or risk <= 0:
            continue
        shock = (1 + week) / (1 + today) - 1
        if not -.18 <= shock <= -.05 or (not ctx["control"] and today <= 0):
            continue
        entries.append((-shock / risk, code))

    def keep(pos, row):
        if row and (row["filing_age"] is not None and row["filing_age"] < 7):
            return False
        return (pos["holdingCalendarDays"] < 7 and .94 * pos["averageCost"] < pos["price"]
                < 1.08 * pos["averageCost"])

    return _portfolio(ctx, entries, keep)


def programs():
    inflow = _program(
        _inflow, "RESIDUAL", "资金持续流入 · 价格滞后",
        "近期价格横盘时，连续三日净流入比间歇流入更可能带来后续补涨。",
        "按成交额选前 120 只，使用决策日前三个连续交易日的新浪主力净流入之和除以三倍近 20 日均成交额。",
        "近五日涨跌在 −4% 至 +3%，当日涨跌幅绝对值低于 4%。三日均净流入，最长持有十自然日，亏 7% 或赚 12% 退出。",
        "保留相同累计净流入为正和价格条件，取消逐日均为正的要求。", "2026-01-05", 60)
    inflow.screen.count = 120
    return {
        "inflow": inflow,
        "rotation": _program(
            _rotation, "RESIDUAL", "行业轮动 · 广度与成交扩张",
            "行业上涨加速且六成成员收涨时，成交扩张可能提高轮动延续性。",
            "按当时行业分组，至少六只有效样本。比较五日涨幅与此前十五日的等效周涨幅，再按行业中位加速度排序。",
            "行业成交额比中位数大于一。行业内按五日涨幅除以波动率选股，每行业一席，最长十四自然日，亏 8% 或五日跌超 3% 退出。",
            "相同加速度、上涨广度和选股规则，取消行业成交额扩张要求。", "2026-09-28", 20),
        "reversal": _program(
            _reversal, "QUALITY", "超跌反转 · 财报排除与收涨确认",
            "已披露利润和营收未负增长时，短期急跌后的收涨确认可能减少继续下跌的损失。",
            "财报生效 7 至 150 日、净资产收益率为正。仅排除已知报表恶化及近期披露，无法排除其他突发利空。",
            "前四日累计跌 5% 至 18%，当日成交额比不超 1.5 且小幅收涨，按跌幅除以波动率排序，最长七自然日，亏 6% 或赚 8% 退出。",
            "保留财报、量能和急跌限制，取消当日收涨要求。", "2026-06-01", 60),
    }
