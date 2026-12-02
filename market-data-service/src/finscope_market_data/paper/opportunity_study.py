"""Point-in-time A06 opportunity returns and A07 event economics. No forward-account writes."""

from contextlib import closing
from pathlib import Path
from statistics import fmean, pstdev
import json
import re
import sqlite3

from ..research_fundamentals import FinancialHistory
from .alpha_catalysts import FrozenNews
from .alpha_daily import get, save
from .alpha_trials import Panel, START, SPLIT, END
from .releases import signals_v1, entry_v2

FILE = "alpha-opportunity-study-v2.json"


def features(panel, h, day, code, group):
    i = panel.days.index(day)
    end = panel.days[i - 1]
    mean, sector, _, rows = group
    _, r5, r1, volume, r20 = next(r for r in rows if r[0] == code)
    bars = [panel.prices[d][code] for d in panel.days[i - 21 : i]]
    returns = [b.close / a.close - 1 for a, b in zip(bars, bars[1:])]
    v = h.valuations.get(end, {}).get(code, (code, None, None, None))
    report = h.report(code, end + "T15:00:00") or {}
    market = panel.index[end]["close"] / panel.index[panel.days[i - 6]]["close"] - 1
    return dict(
        asOf=end,
        market=market,
        sector5=mean,
        breadth=fmean(r[1] > 0 for r in rows),
        sector=sector,
        risk=pstdev(returns),
        shock=returns[-2],
        rebound=r1,
        amountRatio=volume,
        trend=r20,
        pe=v[2],
        roe=report.get("roe"),
        profit=report.get("profit"),
        revenueGrowth=report.get("revenue"),
        filingDate=report.get("effective"),
        phase="开发" if day < SPLIT else "检验",
    )


def minute_rows(db, code, day):
    sym = code + (".SH" if code.startswith("6") else ".SZ")
    rows = {}
    for table in ("overnight_minute", "overnight_historical_minute"):
        for at, raw in db.execute(
            f"SELECT ended_at,payload FROM {table} WHERE code=? AND ended_at BETWEEN ? AND ?",
            (sym, day + "T09:35:00", day + "T15:00:00"),
        ):
            data = json.loads(raw)
            if (data.get("amount") or 0) > 0 and min(
                data[k] for k in ("low", "open", "high", "close")
            ) > 0:
                rows[at] = data
    return sorted(rows.items())


def condition_entries(rows, bar, previous):
    entries = {"open": bar.open}
    if not rows or rows[0][0][11:16] != "09:35":
        return entries
    # Rebase minute returns onto the adjusted daily price. Never treat this study as a raw fill.
    factor = bar.open / rows[0][1]["open"]
    observed = []
    for (at, b), (later, n) in zip(rows, rows[1:]):
        if at[11:16] > "10:25":
            break
        observed.append((at, b))
        if not entry_v2.available_after(at, later):
            break
        for mode in ("pullback", "confirmation"):
            if mode not in entries and entry_v2.entry(
                mode, previous / factor, observed, at
            ):
                entries[mode] = n["open"] * factor
    return entries


def outcome(panel, i, c, entry, n):
    if i + n >= len(panel.days) or not entry:
        return None
    bars = [panel.prices[d].get(c) for d in panel.days[i : i + n + 1]]
    if not all(bars):
        return None
    # Signal study with an exit at D+n open. Arithmetic P&L components use the same entry denominator.
    overnight = sum(b.open - a.close for a, b in zip(bars, bars[1:])) / entry
    gross = bars[-1].open / entry - 1
    # Standardized 3333.33 CNY notional. Actual lots/fees belong to the independent portfolio replay.
    cost = 0.001 + 0.0005 + 10 / (10000 / 3)
    return dict(
        gross=gross,
        overnight=overnight,
        intraday=gross - overnight,
        net=gross - cost,
        mature=panel.days[i + n],
        cost=cost,
    )


def summarize(rows):
    return dict(
        count=len(rows),
        **{
            key: fmean(r[key] for r in rows) if rows else None
            for key in ("net", "overnight", "intraday", "cost")
        },
        win=fmean(r["net"] > 0 for r in rows) if rows else None,
    )


def event_pricing(panel, h, code, available, day):
    dates = [d for d in panel.days if d <= day]
    first = next((i for i, d in enumerate(dates) if d + "T15:00:00" >= available), None)
    before = dates[first - 1] if first is not None and first > 0 else None
    base = panel.prices.get(before, {}).get(code)
    last = panel.prices.get(day, {}).get(code)
    turnover = [
        v.amount
        for d in dates[max(0, (first or 0) - 20) : first or 0]
        if (v := panel.prices.get(d, {}).get(code)) is not None and v.amount > 0
    ]
    past_pe = h.valuations.get(before, {}).get(code, (None, None, None))[2]
    last_pe = h.valuations.get(day, {}).get(code, (None, None, None))[2]
    return dict(
        sinceEvent=last.close / base.close - 1 if base and last else None,
        pricedThrough=day,
        beforeEvent=before,
        amountMultiple=last.amount / fmean(turnover)
        if last and len(turnover) >= 5 and last.amount > 0
        else None,
        peChange=last_pe - past_pe
        if last_pe is not None and past_pe is not None
        else None,
    )


def event_detail(db, code, event, end):
    cut = end if "T" in end else end + "T15:00:00"
    row = db.execute(
        """SELECT v.content,r.url,r.provider_code FROM news_report_version v JOIN news_report r
            ON r.id=v.report_id WHERE v.report_id=? AND v.detected_at<=? AND r.first_seen_at<=?
            AND r.published_at<=? ORDER BY version DESC LIMIT 1""",
        (event["id"], cut, cut, cut),
    ).fetchone()
    content, url, source = row or ("", None, None)
    txt = event["title"] + " " + (content or "")[:1300]
    # A sum for tenders/orders only; never interpret valuations, percentages or profit as order size.
    amount = re.search(
        r"(?:合同金额|订单金额|中标(?:总)?金额|项目总金额|合同总价)[约为：:人民币\s]*(\d+(?:\.\d+)?)\s*(亿元|万元|元)",
        txt,
    )
    amount = (
        float(amount[1]) * {"亿元": 1e8, "万元": 1e4, "元": 1}[amount[2]]
        if amount and event["kind"] == "合同订单"
        else None
    )
    revenue = db.execute(
        """SELECT i.normalized_value FROM financial_report r JOIN financial_line_item i ON i.report_id=r.id
            JOIN instrument s ON s.id=r.instrument_id WHERE (s.code=? OR s.code LIKE ?) AND r.currency='CNY'
            AND r.period_end LIKE '%-12-31' AND r.published_at<=? AND r.updated_at<=? AND r.report_type='ANNUAL' AND i.period_role='CURRENT_YTD'
            AND i.concept_code IN ('REVENUE','OPERATING_REVENUE') AND i.normalized_value IS NOT NULL
            ORDER BY r.period_end DESC LIMIT 1""",
        (code, code + ".%", cut, cut),
    ).fetchone()
    base = float(revenue[0]) if revenue and float(revenue[0]) > 0 else None
    return dict(
        **event,
        source=source,
        url=url,
        excerpt=(content or "")[:780],
        orderAmount=amount,
        annualRevenue=base,
        orderRevenueRatio=amount / base if amount and base else None,
        beneficiary="子公司，合并权益比例待核" if "子公司" in txt else "公告列名主体",
        economics={
            "合同订单": "订单金额对应潜在收入，毛利、履约期与回款须分别核实。",
            "监管批准": "批准改变可销售范围，销量、定价和回款尚需确认。",
            "催化撤销": "原有投资假设需重审，并核实合同负债、款项回收和后续订单。",
            "重大不利": "核实事件对经营、融资或回款的影响。股价反应不能代替损失金额。",
            "财报披露": "核实收入和利润变化的来源、可持续性及经营现金流。",
            "供需变化": "核实实际产销量、售价和单位成本，区分计划与已实现的收益。",
            "产业政策": "核实适用主体、补贴或采购条件、影响期限和实际到账情况。",
        }.get(event["kind"], "经济影响尚待核实。"),
    )


def run(root):
    panel = Panel(root, END)
    newsdb = Path(get(root / "alpha-news-source.json")["path"])
    news = FrozenNews(root, newsdb, panel.days[panel.days.index(START) - 6], END)
    ranks, _, _ = signals_v1.inputs(panel, root, news)
    h = FinancialHistory(root, START, END)
    archived = get(root / "alpha-mechanisms.json", {})
    picked = {
        (o["available"][:10], o["code"])
        for phase in archived.get("results", {}).values()
        for r in phase
        if r["key"] == "rev2" and r["capital"] == 10000
        for o in r["orders"]
        if o["side"] == "BUY" and o["action"] == "成交"
    }
    extra = get(root / "alpha-opportunity-minutes.json", {})
    rows = []
    events = []
    with (
        closing(
            sqlite3.connect(
                (root / "overnight-research.db").resolve().as_uri() + "?mode=ro",
                uri=True,
            )
        ) as db,
        closing(
            sqlite3.connect(newsdb.resolve().as_uri() + "?mode=ro", uri=True)
        ) as nd,
    ):
        for day, goods in ranks["rev2"].items():
            i = panel.days.index(day)
            gm = {g[1]: g for g in panel.groups[day]}
            for rank, (c, s, note) in enumerate(goods, 1):
                f = features(panel, h, day, c, gm[s])
                bar = panel.prices[day].get(c)
                entries = (
                    condition_entries(
                        extra.get(day + "/" + c) or minute_rows(db, c, day),
                        bar,
                        panel.prices[f["asOf"]][c].close,
                    )
                    if bar
                    else {}
                )
                tests = {
                    f"{mode}/{term}": outcome(panel, i, c, price, term)
                    for mode, price in entries.items()
                    for term in (2, 3, 5)
                }
                rows.append(
                    dict(
                        day=day,
                        code=c,
                        name=panel.names.get(c, c),
                        rank=rank,
                        picked=(day, c) in picked,
                        score=entry_v2.score(f),
                        features=f,
                        results=tests,
                    )
                )
        for ex in archived.get("examples", []):
            i = panel.days.index(ex["day"])
            c = ex["code"]
            g = next(
                (g for g in panel.groups[ex["day"]] if any(r[0] == c for r in g[3])),
                None,
            )
            if g:
                f = features(panel, h, ex["day"], c, g)
                bar = panel.prices[ex["day"]].get(c)
                events.append(
                    dict(
                        **event_detail(nd, c, ex, f["asOf"]),
                        **event_pricing(panel, h, c, ex["at"], f["asOf"]),
                        features=f,
                        outcome=outcome(panel, i, c, bar.open, 5) if bar else None,
                    )
                )
    from .releases.rank_v1 import candidates

    spec = get(root / "a03-research-pair.json")["spec"]
    trend = []
    for day in panel.groups:
        i = panel.days.index(day)
        for c, _, _, _ in candidates(panel, day, "ai", spec):
            bar = panel.prices[day].get(c)
            label = outcome(panel, i, c, bar.open, 5) if bar else None
            if label:
                trend.append(dict(day=day, code=c, **label))
    metrics = []
    for phase in ("开发", "检验"):
        sample = [r for r in rows if r["features"]["phase"] == phase]
        last = SPLIT if phase == "开发" else "9999"
        for cut, subset in [
            ("全部", sample),
            ("实际买入", [r for r in sample if r["picked"]]),
            ("未买入", [r for r in sample if not r["picked"]]),
            ("市场五日上涨", [r for r in sample if r["features"]["market"] > 0]),
            ("市场五日下跌", [r for r in sample if r["features"]["market"] <= 0]),
            ("V1 前三", [r for r in sample if r["rank"] <= 3]),
            (
                "V2 前三",
                [
                    r
                    for d in sorted({r["day"] for r in sample})
                    for r in sorted(
                        [x for x in sample if x["day"] == d],
                        key=lambda x: (-x["score"], x["code"]),
                    )[:3]
                ],
            ),
        ]:
            for mode in ("open", "pullback", "confirmation"):
                for term in (2, 3, 5):
                    obs = [
                        v
                        for r in subset
                        if (v := r["results"].get(f"{mode}/{term}"))
                        and v["mature"] < last
                    ]
                    paired = [
                        r["results"][f"open/{term}"]["net"]
                        for r in subset
                        if (v := r["results"].get(f"{mode}/{term}"))
                        and v["mature"] < last
                        and r["results"].get(f"open/{term}")
                    ]
                    metrics.append(
                        dict(
                            pairedOpen=fmean(paired) if paired else None,
                            phase=phase,
                            group=cut,
                            mode=mode,
                            days=term,
                            total=len(subset),
                            **summarize(obs),
                        )
                    )
    from .alpha_tape import RawTape
    from .alpha_replay import sources_of_return

    tape = RawTape(root, panel.days[panel.days.index(START) - 1], END)
    attribution = {
        phase: sources_of_return(r, tape)
        for phase, batch in archived.get("results", {}).items()
        for r in batch
        if r["key"] == "rev2" and r["capital"] == 10000
    }
    save(
        root / FILE,
        dict(
            attribution=attribution,
            start=START,
            end=END,
            split=SPLIT,
            rows=rows,
            metrics=metrics,
            events=events,
            trendOutcomes=trend,
        ),
    )


if __name__ == "__main__":
    run(Path("data"))
