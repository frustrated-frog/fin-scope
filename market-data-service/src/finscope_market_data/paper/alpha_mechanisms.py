"""Fixed hypotheses based exclusively on information available at the preceding close."""

from collections import defaultdict
from statistics import fmean
from ..research_fundamentals import FinancialHistory
from .alpha_quality import quality_rows
from .alpha_trials import candidates

POLICIES = {
    "hold": ("被动等额对照", 999, "期初按证券代码固定散列等额选择，持有至期末。"),
    "lead": ("A01 原行业领涨对照", 10, "行业五日领先、广度和成交额上升，选择领涨股。"),
    "a03": ("A03 原版", 20, "20 日趋势中低波缩量回踩，按冻结公式排序。"),
    "noRisk": ("A03 去低波", 20, "仅移除风险分母和低波门槛，保留其他条件。"),
    "sector": ("A03 加行业强度", 20, "原版信号且行业 5 日、20 日均跑赢沪深 300。"),
    "restart": ("A03 回踩后二次启动", 20, "上一日出现原信号，随后一日收盘突破前高且成交额增加。"),
    "both": ("A03 行业强度与二次启动", 20, "二次启动且行业两个窗口都跑赢沪深 300。"),
    "regime": ("A03 加市场状态", 20, "原版信号且沪深 300 位于 20 日均线之上、5 日上涨。"),
    "fund": ("A03 加基本面估值", 20, "原版信号叠加已披露的营收、利润、ROE 与 PE 过滤（沿用 A04）。"),
    **{
        f"lead{n}": (
            f"A05 强行业领涨 · {n} 日",
            n,
            "行业 5/20 日领先、至少六成上涨。行业内五日涨幅前 20%，排除单日涨超 7%、五日涨超 20% 或成交额超过 2.5 倍；行业转弱或个股五日相对排名跌至后半区退出。",
        )
        for n in (5, 10, 20)
    },
    **{
        f"rev{n}": (
            f"A06 条件流动性反转 · {n} 日",
            n,
            "指数或行业单日跌幅至少 1%，个股较指数和行业均多跌至少 2 个百分点，成交额超过 1.5 倍。次日收涨、低点未再下破；筛除已知重大不利事件。",
        )
        for n in (2, 3, 5)
    },
    "event": (
        "A07 订单与审批催化",
        5,
        "受益主体须为新闻标题明确列名的公司。最近三个交易日已确认的经营项目中标、销售或供货订单、医药器械监管批准。剔除买地与金融工具中标。行业五日跑赢市场，个股收涨且成交额超过均值；利空、行业转弱或持满 5 日退出。",
    ),
}


def build(panel, root, news, spec):
    h = FinancialHistory(root, min(panel.groups), max(panel.groups))
    ranks = {k: {} for k in POLICIES}
    strong_days, weak_lead, coverage, examples, adverse = {}, {}, {}, [], {}
    laggards = {}
    previous, shocks = [], {}
    old = spec["formula"]
    if "/ max(risk, 0.01)" not in old or " and risk < 0.035" not in old:
        raise ValueError("A03 冻结公式与消融版本不匹配")
    no_risk = dict(spec, formula=old.replace("/ max(risk, 0.01)", "").replace(" and risk < 0.035", ""))
    for d, groups in panel.groups.items():
        i = panel.days.index(d)
        prev, older = panel.days[i - 1], panel.days[i - 2]
        m5 = panel.index[prev]["close"] / panel.index[panel.days[i - 6]]["close"] - 1
        m20 = panel.index[prev]["close"] / panel.index[panel.days[i - 21]]["close"] - 1
        market_ok = m5 > 0 and panel.index[prev]["close"] > fmean(
            panel.index[x]["close"] for x in panel.days[i - 20 : i]
        )
        names = {v[0]: c for c, v in h.valuations.get(prev, {}).items()}
        notes, feeds = news.window(panel.days[i - 5], prev + "T15:00:00", names)
        covered = all(len(feeds[x]) >= 2 for x in panel.days[i - 3 : i])
        coverage[d] = dict(covered=covered, events=sum(map(len, notes.values())), stocks=len(names))
        bad = {c for c, ns in notes.items() if any(n["kind"] == "重大不利" for n in ns)}
        withdrawn = {c for c, ns in notes.items() if any(n["kind"] == "催化撤销" for n in ns)}
        adverse[d] = bad | withdrawn

        def rank(key, s):
            return [(c, g, n) for c, g, _, n in candidates(panel, d, key, s)]

        fixed = rank("ai", spec)
        ranks["a03"][d] = fixed
        ranks["noRisk"][d] = rank("ai", no_risk)
        ranks["hold"][d] = rank("hold", None)
        ranks["lead"][d] = rank("lead", None)
        weak_lead[d] = {s for _, s, strong, _ in groups if strong}
        good = {s for r, s, _, rs in groups if r > m5 and fmean(x[4] for x in rs) > m20}
        strong_days[d] = {s for r, s, _, rs in groups if s in good and fmean(x[1] > 0 for x in rs) >= 0.60}
        fundamentals = {c for _, c, _, _ in quality_rows(h, prev, groups)}
        ranks["sector"][d] = [x for x in fixed if x[1] in good]
        ranks["fund"][d] = [x for x in fixed if x[0] in fundamentals]
        ranks["regime"][d] = fixed if market_ok else []
        confirmed = []
        for c, s, n in previous:
            a = panel.prices[older].get(c)
            b = panel.prices[prev].get(c)
            if a and b and b.close > a.high and b.amount > a.amount:
                confirmed.append((c, s, "回踩次日突破前高且增量；" + n))
        ranks["restart"][d] = confirmed
        ranks["both"][d] = [x for x in confirmed if x[1] in good]
        previous = fixed
        leaders, reversal, catalysts, next_shocks = [], [], [], {}
        laggards[d] = set()
        market1 = panel.index[prev]["close"] / panel.index[older]["close"] - 1
        for mean, sector, _, rows in groups:
            returns = fmean(r[2] for r in rows)
            for idx, (c, r5, r1, volume, r20) in enumerate(sorted(rows, key=lambda x: (-x[1], x[0]))):
                if idx * 2 >= len(rows):
                    laggards[d].add(c)
                if (
                    sector in strong_days[d]
                    and r20 > 0
                    and idx * 5 < len(rows)
                    and 0 < r5 <= 0.20
                    and 0 < r1 <= 0.07
                    and 0.8 <= volume <= 2.5
                ):
                    leaders.append(
                        (
                            -mean,
                            -r5,
                            c,
                            sector,
                            f"行业五日 {mean:+.1%}，行业内排名 {idx + 1}/{len(rows)}，成交额 {volume:.1f} 倍",
                        )
                    )
                if min(returns, market1) <= -0.01 and r1 - min(returns, market1) <= -0.02 and volume > 1.5:
                    next_shocks[c] = (r1 - returns, volume)
                prior = panel.prices[older].get(c)
                if (
                    c in shocks
                    and covered
                    and c in h.valuations.get(prev, {})
                    and "ST" not in h.valuations[prev][c][0].upper()
                    and c not in bad
                    and r1 > 0
                    and prior
                    and panel.prices[prev][c].low >= prior.low
                ):
                    gap, v = shocks[c]
                    reversal.append(
                        (gap, c, sector, f"冲击日相对行业 {gap:+.1%}，成交额 {v:.1f} 倍，次日企稳")
                    )
                active = [
                    n
                    for n in notes.get(c, [])
                    if n["kind"] in ("合同订单", "监管批准") and n["published"] >= panel.days[i - 3]
                ]
                if (
                    active
                    and c not in bad
                    and r1 > max(0, returns)
                    and r5 < 0.15
                    and volume > 1
                    and mean > m5
                ):
                    n = active[-1]
                    catalysts.append((-r1, c, sector, n["title"] + " · " + n["at"]))
                    examples.append(dict(day=d, code=c, name=panel.names.get(c, c), **n))
        shocks = next_shocks
        for n in (5, 10, 20):
            ranks[f"lead{n}"][d] = [(c, s, t) for _, _, c, s, t in sorted(leaders)]
        for n in (2, 3, 5):
            ranks[f"rev{n}"][d] = [(c, s, t) for _, c, s, t in sorted(reversal)]
        ranks["event"][d] = [(c, s, t) for _, c, s, t in sorted(catalysts)]
    return ranks, strong_days, weak_lead, coverage, examples, adverse, laggards
