"""A04. Reported earnings growth at a reasonable valuation, reselected every 20 sessions."""

from datetime import date
from pathlib import Path

from ..research_fundamentals import FinancialHistory
from .alpha_trials import Panel, CAPITALS, START, SPLIT, END, gate, replay


def quality_rows(history, cutoff, groups):
    out = []
    valuations = history.valuations.get(cutoff, {})
    for _, sector, _, rows in groups:
        for code, *_ in rows:
            val = valuations.get(code)
            r = history.report(code, cutoff + "T15:00:00")
            if not val or not r or not val[2] or not 0 < val[2] <= 30:
                continue
            if (
                "ST" in val[0].upper()
                or (date.fromisoformat(cutoff) - date.fromisoformat(r["period"])).days > 210
            ):
                continue
            if (r["profit"] or 0) <= 0.10 or (r["revenue"] or 0) <= 0 or (r["roe"] or 0) <= 0:
                continue
            score = min(r["profit"], 1) / val[2]
            note = f"{r['period']} 财报，利润同比 {r['profit']:.1%}、营收同比 {r['revenue']:.1%}；{cutoff} 市盈率 {val[2]:.1f} 倍"
            out.append((-score, code, sector, note))
    return sorted(out)


def study(root):
    from .alpha_daily import save

    p = Panel(root, END)
    h = FinancialHistory(root, START, END)
    p.quality = {}
    for d in p.groups:
        prev = p.days[p.days.index(d) - 1]
        p.quality[d] = quality_rows(h, prev, p.groups[d])
    results = {}
    for label, days in (
        ("开发", [d for d in p.groups if d < SPLIT]),
        ("检验", [d for d in p.groups if d >= SPLIT]),
    ):
        results[label] = [
            replay(
                p,
                days,
                k,
                cap,
                {"days": 20, "stop": 8, "title": "A04 · 盈利增长与合理估值"} if k == "quality" else None,
            )
            for cap in CAPITALS
            for k in ("quality", "hold")
        ]
    save(
        root / "alpha-quality.json",
        dict(
            results=results,
            gates={"quality": gate(results["检验"], "quality")},
            coverage={d: len(rows) for d, rows in p.quality.items()},
        ),
    )


if __name__ == "__main__":
    study(Path("data"))
