"""PIT event study starting at first eligible observation, including events that never generated a buy signal."""

from contextlib import closing
from pathlib import Path
from statistics import fmean
import json
import sqlite3

from .alpha_daily import get, save
from .alpha_trials import Panel, START, END
from .opportunity_decisions import Finding
from .opportunity_study import FILE, event_detail, outcome, event_pricing
from ..research_fundamentals import FinancialHistory
from .research import RESEARCH_MODEL, invoke


def build(root):
    panel = Panel(root, END)
    h = FinancialHistory(root, panel.days[0], END)
    windows = get(
        root
        / f"alpha-news-windows-v2-{panel.days[panel.days.index(START) - 6]}-{END}.json"
    )["windows"]
    history = get(root / FILE)
    selected = {(r["id"], r["day"]) for r in history["events"]}
    items = []
    seen = set()
    source = Path(get(root / "alpha-news-source.json")["path"])
    with closing(
        sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        for d, groups in panel.groups.items():
            i = panel.days.index(d)
            prev = panel.days[i - 1]
            cut = prev + "T15:00:00"
            gs = {r[0]: (g[1], g[0], r[3]) for g in groups for r in g[3]}
            events, _ = windows[panel.days[i - 5] + "/" + cut]
            for c, notes in events.items():
                for n in notes:
                    key = (n["id"], n["title"])
                    if key in seen or n["at"] > cut:
                        continue
                    seen.add(key)
                    event = event_detail(db, c, n, prev)
                    b = panel.prices[d].get(c)
                    group = gs.get(c)
                    event.update(
                        code=c,
                        name=panel.names.get(c, c),
                        day=d,
                        qualified=(n["id"], d) in selected,
                        eligible=bool(group),
                        sector=group[0] if group else None,
                        amountRatio=group[2] if group else None,
                        **event_pricing(panel, h, c, n["at"], prev),
                        outcome=outcome(panel, i, c, b.open, 5) if b else None,
                    )
                    items.append(event)
    cohorts = []
    for kind in sorted({v["kind"] for v in items}):
        for chosen in (True, False):
            subset = [
                v for v in items if v["kind"] == kind and v["qualified"] == chosen
            ]
            obs = [v["outcome"]["net"] for v in subset if v["outcome"]]
            cohorts.append(
                dict(
                    kind=kind,
                    qualified=chosen,
                    total=len(subset),
                    mature=len(obs),
                    net=fmean(obs) if obs else None,
                    win=fmean(x > 0 for x in obs) if obs else None,
                )
            )
    value = dict(start=START, end=END, items=items, cohorts=cohorts)
    save(root / "alpha-event-population.json", value)
    return value


def review(root, value, ask=invoke):
    path = root / "alpha-event-population-lesson.json"
    if get(path, {}).get("end") == value["end"]:
        return
    available = sorted(
        (v for v in value["items"] if v["outcome"]), key=lambda v: v["outcome"]["net"]
    )
    examples = [
        {
            k: v[k]
            for k in (
                "title",
                "at",
                "url",
                "kind",
                "outcome",
                "sinceEvent",
                "beneficiary",
                "annualRevenue",
                "orderAmount",
            )
        }
        for v in (available[:5] + available[-5:])
    ]
    report = ask(
        Finding,
        "以下是全部有当时可得时间的事件及 V1 入选对照。解释组间差异和选择偏差。分析订单规模、利润和回款、"
        "上下游及行业影响，区分已核实和假说，禁止用股价倒推因果。每节不超过180个汉字。"
        + json.dumps(
            dict(cohorts=value["cohorts"], examples=examples), ensure_ascii=False
        ),
    )
    save(path, dict(end=value["end"], model=RESEARCH_MODEL, **report.model_dump()))


if __name__ == "__main__":
    root = Path("data")
    review(root, build(root))
