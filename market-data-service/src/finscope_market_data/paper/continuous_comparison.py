"""Independent fixed-rule accounts using the frozen #17/#18 strategy versions."""
from datetime import datetime
from itertools import combinations
import json

from ..forecast.trading_calendar import previous_session
from . import allocation_options, allocation_observation, performance_ledger
from .engine import COMMISSION_RATE, MIN_COMMISSION, SHANGHAI, money

SOURCES = {17: "AI_TREND", 18: "AI_DEFENSIVE"}
CAPITALS = (10000, 100000)
MODES = {"ORIGINAL": "原规则", "LOTS_GATE": "整手分配保留收益门槛", "LOTS": "整手分配"}


def enroll(lab):
    """Idempotent startup enrollment. Earlier strategy versions and books remain read-only."""
    with lab.db() as db:
        db.execute("BEGIN IMMEDIATE")
        for source, family in SOURCES.items():
            row = db.execute("SELECT spec,history FROM paper_version WHERE id=?", (source,)).fetchone()
            if not row:
                continue
            parent, history = (json.loads(row[key]) for key in ("spec", "history"))
            rule = parent["rule"]
            if rule.get("recipe", {}).get("family") != family or not history.get("classicSnapshots"):
                continue
            for capital in CAPITALS:
                for mode, label in MODES.items():
                    fingerprint = f"allocation-study-v1:{source}:{capital}:{mode}"
                    spec = {**parent, "capital": capital, "parent": None,
                            "origin": f"#{source} 独立连续对照 · {label} · {capital // 10000}万",
                            "rule": {**rule, "studyMode": mode, "studySource": source,
                                     "name": f"#{source} {label} · {capital // 10000}万"}}
                    stored = dict(studySource=source, studyMode=mode, engine="FORWARD_ALLOCATION_STUDY", curve=[])
                    insert = db.execute(
                        "INSERT OR IGNORE INTO paper_version(fingerprint,spec,history,created) VALUES(?,?,?,?)",
                        (fingerprint, json.dumps(spec, ensure_ascii=False), json.dumps(stored), datetime.now(SHANGHAI).isoformat()),
                    )
                    if insert.rowcount:
                        lab.open_account(db, insert.lastrowid, lab.spec(db, insert.lastrowid))


def lot_choice(book, ceilings, signals, histories, recipe, at, refs, hold):
    """Same shortlist, reallocate to reachable lots; forecasts are recorded but do not veto buys."""
    codes = sorted(
        (c for c, w in ceilings.items() if w > 0 and c in signals and c in histories and c in book["marks"]),
        key=lambda c: (-signals[c]["score"], c),
    )
    for count in range(min(recipe.holdings, len(codes)), 0, -1):
        for group in combinations(codes, count):
            weight = min(recipe.maxWeight, recipe.exposure / count)
            weights = {
                c: allocation_observation.affordable_weight(
                    c, book["marks"][c], weight, book["equity"], hold["shares"].get(c, 0)
                )
                for c in group
            }
            if not all(weights.values()):
                continue
            full = allocation_options.build(
                book, weights, signals, histories, recipe, at, refs, require_positive_edge=False
            )[-1]
            if full["blocked"] is None and all(full["shares"].get(c, 0) for c in group):
                return full
            if full["shares"] == hold["shares"] and all(hold["shares"].get(c, 0) for c in group):
                return hold
    # Keep eligible incumbents when the next entry cannot execute; do not hold dropped names indefinitely.
    existing = {c: w for c, w in hold["weights"].items() if c in ceilings and ceilings[c] > 0}
    sell_only = allocation_options.build(
        book, existing, signals, histories, recipe, at, refs, require_positive_edge=False
    )[-1]
    if sell_only["blocked"] is None and all(change["delta"] < 0 for change in sell_only["changes"]):
        return sell_only
    return hold


def account_closes(db, version, through):
    params = (version, through + "Z") if through else (version, "9999")
    return {
        at[:10]: equity for at, equity in db.execute(
            """SELECT at,json_extract(point,'$.equity') FROM paper_point
               WHERE id=? AND at<? AND substr(at,12,5)='15:00'
               AND NOT EXISTS(
                   SELECT 1 FROM json_each(point,'$.stale') s
                   JOIN json_each(point,'$.holdings') h ON s.value=h.key
               )
               ORDER BY at""", params
        )
    }


def report(db, source, through, index_store=None):
    versions = db.execute("""
        SELECT v.id,a.started,a.lifecycle,json_extract(v.spec,'$.capital') AS capital,
            json_extract(v.history,'$.studyMode') AS mode
        FROM paper_version v JOIN paper_account a USING(id)
        WHERE json_extract(v.history,'$.studySource')=? ORDER BY capital, mode
    """, (source,)).fetchall()
    groups = []
    for capital in CAPITALS:
        matched = [dict(row) for row in versions if row["capital"] == capital]
        if len(matched) != len(MODES):
            continue
        series = {v["id"]: account_closes(db, v["id"], through) for v in matched}
        shared = sorted(set.intersection(*(set(x) for x in series.values())))
        for v in matched:
            version = v["id"]
            v.update(net=series[version][shared[-1]] / capital - 1 if shared else None, closes=len(series[version]))
            fills = db.execute("""
                SELECT json_extract(e.value,'$.fee'),json_extract(e.value,'$.price'),json_extract(e.value,'$.quantity')
                FROM paper_point p,json_each(p.point,'$.events') e
                WHERE p.id=? AND p.at<=? AND json_extract(e.value,'$.action')='成交'
            """, (version, shared[-1] + "T15:00:00+08:00" if shared else "")).fetchall()
            min_extra = None
            if shared and all(price and quantity for _, price, quantity in fills):
                proportional = [money(money(price * quantity) * COMMISSION_RATE) for _, price, quantity in fills]
                min_extra = money(sum(max(0., MIN_COMMISSION - fee) for fee in proportional))
            v.update(fills=len(fills), fees=money(sum(fee or 0. for fee, _, _ in fills)), minCommissionExtra=min_extra)
        benchmark = None
        if shared:
            first = min(d for values in series.values() for d in values)
            baseline = previous_session(datetime.fromisoformat(first).date())
            prices = performance_ledger.benchmark_levels(index_store, [str(baseline), *shared], capital) if baseline else {}
            if shared[-1] in prices:
                benchmark = prices[shared[-1]] / capital - 1
        groups.append(dict(capital=capital, dates=shared, accounts=matched,
                           cashNet=0. if shared else None, benchmark=benchmark))
    return groups
