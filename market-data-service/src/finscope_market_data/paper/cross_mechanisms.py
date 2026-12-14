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


def _migration(ctx):
    entries = []
    for code, row in ctx["rows"].items():
        trend = row.get("migration")
        week = row["momentum_5"]
        if not trend or week is None or not -.05 <= week <= .07 or trend["recent"] <= 0:
            continue
        if trend["sector"] <= 0 or trend["spread"] <= 0 or trend["breadth"] < .6:
            continue
        if not ctx["control"] and not trend["crossed"]:
            continue
        entries.append((trend["spread"], trend["recent"], code))
    ordered = sorted(entries, key=lambda x: (-x[0], -x[1], x[2]))
    ranks = [(-i, code) for i, (_, _, code) in enumerate(ordered)]

    def keep(pos, row):
        trend = (row or {}).get("migration")
        return (pos["holdingCalendarDays"] < 7 and pos["price"] > .93 * pos["averageCost"]
                and (not trend or trend["spread"] > 0))

    return _portfolio(ctx, ranks, keep, diversify=True)


def _contracts(ctx):
    entries = []
    for code, row in ctx["rows"].items():
        if row.get("order_event") != "NEW":
            continue
        change, amount = row["return_1"], row["avg_amount_20"]
        if change is None or not -.04 < change < .06 or not amount:
            continue
        if not ctx["control"] and change <= 0:
            continue
        entries.append((amount, code))

    def keep(pos, row):
        return ((row or {}).get("order_event") != "BLOCKED" and pos["holdingCalendarDays"] < 5
                and .94 * pos["averageCost"] < pos["price"] < 1.10 * pos["averageCost"])

    return _portfolio(ctx, entries, keep)


def programs():
    inflow = _program(
        _inflow, "RESIDUAL", "资金持续流入 · 价格滞后",
        "近期价格横盘时，连续三日净流入比间歇流入更可能带来后续补涨。",
        "按成交额选前 120 只，使用决策日前三个连续交易日的新浪主力净流入之和除以三倍近 20 日均成交额。",
        "近五日涨跌在 −4% 至 +3%，当日涨跌幅绝对值低于 4%。三日均净流入，最长持有十自然日，亏 7% 或赚 12% 退出。",
        "保留相同累计净流入为正和价格条件，取消逐日均为正的要求。", "2026-01-05", 60)
    inflow.screen.count = 120
    migration = _program(
        _migration, "RESIDUAL", "行业资金迁移 · 净流入转强",
        "相同成分股的资金流由弱转强时，新近领先的行业比已经领先的行业更有延续性。",
        "日均成交额前 300 只中，按当时已知行业分组。比较决策日前两组三日净流入除以三倍近 20 日均成交额，"
        "每行业至少四只有效股票，行业与样本整体分别取中位数。",
        "行业从不高于样本中位数转为领先，近期中位数为正且六成净流入。按行业领先幅度及个股流入强度选股，"
        "五日涨跌 −5% 至 +7%，每行业一席。最长七自然日，亏 7% 或行业失去领先时退出。",
        "保留近期正流入、广度及行业领先条件，取消前一窗口不得领先的限制。", "2026-09-28", 20)
    migration.screen.count = 300
    contracts = _program(
        _contracts, "DISCLOSURE", "订单催化 · 新消息与收涨确认",
        "有明确主体的中标或卖方签约消息出现后，决策日收涨确认能否改善短期扣费结果？",
        "按新闻版本首次可用时间匹配发行人。只取相邻收盘间发布且新获知的订单，五个交易日内同一公司只认一次，"
        "剔除意向、候选、补充协议、明确的跨期汇总和近期撤销或重大不利消息。未假定合同额等于利润。",
        "近 20 日均成交额至少 5000 万元，按流动性排序，决策日收涨且低于 6%。最长五自然日，"
        "亏 6%、赚 10% 或出现不利消息时退出。",
        "同一批订单、相同持仓退出规则，取消收涨确认，仍要求决策日涨跌在 −4% 到 +6% 之间。",
        "2026-09-28", 20)
    contracts.screen.count = 6000
    return {
        "inflow": inflow,
        "migration": migration,
        "contracts": contracts,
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
