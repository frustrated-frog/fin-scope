"""Optional point-in-time inputs for economically motivated daily proposals."""

from datetime import date, timedelta
import json
from pathlib import Path
from .alpha_catalysts import NewsArchive, active_benefits
from ..research_fundamentals import FinancialHistory

EXTRA = {
    "pe",
    "roe",
    "profit",
    "revenue",
    "sector20",
    "market20",
    "orderEvent",
    "approvalEvent",
    "adverseEvent",
    "newsCovered",
    "excess1",
}


class ResearchInputs:
    def __init__(self, panel):
        self.history = FinancialHistory(panel.root, panel.days[0], panel.days[-1])
        binding = panel.root / "alpha-news-source.json"
        path = Path(json.loads(binding.read_bytes())["path"]) if binding.exists() else None
        self.news = NewsArchive(path, panel.days[0], panel.days[-1])
        self.by_day = {}

    def date_inputs(self, panel, i):
        prev = panel.days[i - 1]
        if prev not in self.by_day:
            vals = self.history.valuations.get(prev, {})
            names = {v[0]: c for c, v in vals.items()}
            ev, feeds = self.news.window(panel.days[i - 5], prev + "T15:00:00", names)
            covered = all(len(feeds[x]) >= 2 for x in panel.days[i - 3 : i])
            self.by_day[prev] = (ev, covered, vals)
        return self.by_day[prev]

    def values(self, panel, i, c):
        prev = panel.days[i - 1]
        ev, covered, vals = self.date_inputs(panel, i)
        val = vals.get(c)
        filing = self.history.report(c, prev + "T15:00:00")
        if filing and date.fromisoformat(filing["period"]) < date.fromisoformat(prev) - timedelta(days=210):
            filing = None
        active = {n["kind"] for n in active_benefits(ev.get(c, []), panel.days[i - 3])}
        return dict(
            pe=val[2] if val else None,
            **{k: filing.get(k) if filing else None for k in ("roe", "profit", "revenue")},
            newsCovered=int(covered),
            orderEvent=int("合同订单" in active) if covered else None,
            approvalEvent=int("监管批准" in active) if covered else None,
            adverseEvent=int(bool({"重大不利", "催化撤销"} & {n["kind"] for n in ev.get(c, [])}))
            if covered
            else None,
        )
