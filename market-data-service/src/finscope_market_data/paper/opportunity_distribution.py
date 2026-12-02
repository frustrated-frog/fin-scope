"""Mature, point-in-time peer returns and comparable forward alternatives."""

from pathlib import Path
from statistics import fmean, median
from .alpha_daily import get, save


def distribution(values, cost, min_samples=10):
    values = sorted(values)
    result = dict(
        samples=len(values),
        net=None,
        win=None,
        payoff=None,
        downside=None,
        median=None,
        worst=None,
        lossMean=None,
        cost=cost,
    )
    if len(values) < min_samples or cost is None:
        return result
    adjusted = [x - cost for x in values]
    wins = [x for x in adjusted if x > 0]
    loss = [-x for x in adjusted if x < 0]
    idx = (len(values) - 1) * 0.1
    lo = int(idx)
    return result | dict(
        net=fmean(adjusted),
        median=median(adjusted),
        downside=adjusted[lo]
        + (idx - lo) * (adjusted[min(lo + 1, len(values) - 1)] - adjusted[lo]),
        worst=adjusted[0],
        win=len(wins) / len(values),
        payoff=fmean(wins) / fmean(loss) if wins and loss else None,
        lossMean=fmean(loss) if loss else None,
    )


def distance(a, b, scales):
    return sum(
        abs(a[k] - b[k]) / v if a.get(k) is not None and b.get(k) is not None else 1.0
        for k, v in scales.items()
    )


def estimate_opportunity(study, family, features, events, asof, cost):
    cutoff = asof[:10]
    if family == "A06":
        pool = [
            r
            for r in study["rows"]
            if (o := r["results"].get("open/3"))
            and o["mature"] <= cutoff
            and (r["features"]["market"] > 0) == (features["market"] > 0)
        ]
        pool.sort(
            key=lambda r: distance(
                r["features"],
                features,
                {"shock": 0.04, "rebound": 0.03, "risk": 0.02, "breadth": 0.3},
            )
        )
        obs = [r["results"]["open/3"]["gross"] for r in pool[:15]]
        desc = "同市场方向，按冲击、反弹、波动和行业宽度取最近似的15个历史机会"
    elif family == "A07":
        event = next(
            (e for e in reversed(events) if e["kind"] not in ("重大不利", "催化撤销")),
            None,
        )
        past = [
            r
            for r in study.get("economicCases", [])
            if event
            and r["kind"] == event["kind"]
            and r["outcome"]
            and r["outcome"]["mature"] <= cutoff
            and r["at"] <= (asof if "T" in asof else asof + "T15:00:00")
            and r["code"] != event.get("code", "")
            and not any(s["id"] == event["id"] for s in r["reports"])
        ]

        def similar(r):
            e = event or {}
            v = r["impact"]
            impact = e.get("impact", {})
            return (
                (r.get("sector") != features.get("sector")) * 0.55
                + distance(v, impact, {"scale": 0.25, "netMargin": 0.12})
                + distance(r, e, {"sinceEvent": 0.08})
            )

        past.sort(key=similar)
        obs = [r["outcome"]["gross"] for r in past[:30]]
        desc = (
            "同类型独立经济事件，按订单规模、盈利能力、价格反应和行业匹配；含未入选事件"
        )
    else:
        pool = [r for r in study.get("trendCases", []) if r["mature"] <= cutoff]
        pool.sort(
            key=lambda r: distance(
                r,
                features,
                {
                    "market": 0.04,
                    "sector5": 0.05,
                    "risk": 0.03,
                    "rebound": 0.04,
                    "trend": 0.15,
                },
            )
        )
        obs = [r["gross"] for r in pool[:35]]
        desc = "同类趋势机会，按市场、行业、波动、反弹和二十日趋势匹配"
    return distribution(obs, cost) | dict(
        horizon={"A06": 3, "A03": 5, "A07": 5}[family],
        basis=desc
        + "。从下一次开盘计，按当前名义预算估算往返费用及滑点；少于10条留空。",
    )


def context(root, study):
    return {
        **study,
        "economicCases": get(root / "event-economic-cases.json", {}).get("items", []),
        "trendCases": get(root / "trend-opportunity-cases.json", []),
    }


def alternatives(rows, held):
    by = {r["code"]: r for r in rows}
    for r in rows:
        est = r["estimate"]
        comps = []
        for c, p in held.items():
            old = by.get(c)
            if not old or c == r["code"] or not old.get("price"):
                continue
            current = old["estimate"]
            n = sum(q for _, q in p["lots"])
            amount = n * old["price"]
            # From today: sell old now vs sell old at horizon; both paths contain one old disposal.
            # Compare new round-trip vs old gross continuation. A disposal cost difference is not forecast.
            if (
                amount > 0
                and est.get("net") is not None
                and current.get("net") is not None
                and current.get("cost") is not None
            ):
                comps.append(
                    dict(
                        code=c,
                        name=old["name"],
                        delta=est["net"] - current["net"] - current["cost"],
                    )
                )
        r["versusHoldings"] = comps
        r["cashEdge"] = est.get("net")


def build(root):
    from .alpha_trials import Panel, END
    from math import sqrt

    panel = Panel(root, END)
    study = get(root / "alpha-opportunity-study-v2.json")
    labels = {(v["day"], v["code"]): v for v in study["trendOutcomes"]}
    records = []
    for day, groups in panel.groups.items():
        i = panel.days.index(day)
        hist = panel.days[i - 21 : i]
        market = panel.index[hist[-1]]["close"] / panel.index[hist[-6]]["close"] - 1
        for sector5, _, _, members in groups:
            for code, _, r1, _, r20 in members:
                if (day, code) not in labels:
                    continue
                closes = [panel.prices[d][code].close for d in hist]
                returns = [b / a - 1 for a, b in zip(closes, closes[1:])]
                m = fmean(returns)
                records.append(
                    dict(
                        **labels[day, code],
                        market=market,
                        sector5=sector5,
                        rebound=r1,
                        trend=r20,
                        risk=sqrt(fmean((r - m) ** 2 for r in returns)),
                    )
                )
    save(root / "trend-opportunity-cases.json", records)


if __name__ == "__main__":
    build(Path("data"))
