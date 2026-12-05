"""Replay frozen momentum rules on the original account's observed decision schedule."""
from bisect import bisect_right
from collections import Counter
from datetime import datetime, timedelta
import json
from statistics import fmean

from . import decision_inputs
from .engine import advance, money, new_book, score


def frames(panel, points):
    """Recover the last visible bar for each name without filling missed decision times."""
    times = {code: [bar.observed_at for bar in bars] for code, bars in panel.items()}
    for observed in points:
        at = datetime.fromisoformat(observed["at"])
        stale = set(observed.get("stale", ()))
        # Early ledger rows predate the separate stale list. A stored score proves membership.
        visible = (set(panel) - stale if "stale" in observed else
                   {code for code, value in observed["scores"].items() if value is not None})
        histories = {}
        for code in sorted(visible):
            index = bisect_right(times[code], at)
            if index and times[code][index - 1] == at:
                histories[code] = panel[code][max(0, index - 49):index]
        signal_times = [datetime.fromisoformat(e["available"]) for e in observed["events"] if e["action"] == "信号"]
        yield at, histories, max(signal_times, default=at + timedelta(seconds=45 if stale else 3)), visible


def fill_key(event):
    return tuple(event[k] for k in ("code", "side", "quantity", "price", "fee"))


def replay(panel, points, rule, capital, *, recorded_scores=True, snapshots=None):
    book = new_book(capital)
    attribution = Counter()
    rejected = Counter()
    matching = Counter()
    exposed = []
    previous = dict(equity=capital, benchmark=capital, holdings={})
    marked = {}
    for observed, (at, histories, announced, visible) in zip(points, frames(panel, points)):
        snapshot = (snapshots or {}).get(observed["at"])
        universe = list(panel)
        if snapshot:
            histories, announced, universe = snapshot
            visible = set(histories)
        if recorded_scores and not snapshot:
            # The rule's score is independent of holdings. Both exit variants can use the same stored rankings.
            observed_scores = {code: observed["scores"].get(code) if code in histories else None for code in panel}
            current = advance(book, rule, histories, at, announced, capital, universe=list(panel),
                              decide=lambda *_: (None, observed_scores))
        else:
            current = advance(book, rule, histories, at, announced, capital, universe=universe)
        matching["missingQuotes"] += len(visible - histories.keys())
        matching["scoreFrames"] += current["scores"] == observed["scores"]
        matching["equityFrames"] += current["equity"] == observed["equity"]
        fills = [e for e in current["events"] if e["action"] == "成交"]
        recorded = Counter(fill_key(e) for e in observed["events"] if e["action"] == "成交")
        matching["actualFills"] += recorded.total()
        matching["matchedFills"] += (Counter(map(fill_key, fills)) & recorded).total()
        rejected.update(e["reason"] for e in current["events"] if e["action"] == "未成交")

        updated = marked | {c: bars[-1].close for c, bars in histories.items()}
        holdings = previous["holdings"]
        invested = sum(qty * marked[code] for code, qty in holdings.items())
        carry = sum(qty * (updated[code] - marked[code]) for code, qty in holdings.items())
        pool_change = current["benchmark"] - previous["benchmark"]
        exposure = invested / previous["benchmark"] * pool_change
        fills_to_mark = sum((1 if e["side"] == "BUY" else -1) * e["quantity"] * (updated[e["code"]] - e["price"])
                            for e in fills)
        fees = sum(e["fee"] for e in fills)
        attribution.update(dict(exposure=exposure - pool_change, selection=carry - exposure,
                                tradeToMark=fills_to_mark, fees=-fees,
                                residual=current["equity"] - previous["equity"] - carry - fills_to_mark + fees))
        exposed.append(sum(qty * updated[code] for code, qty in current["holdings"].items()) / current["equity"])
        previous, marked = current, updated
    return dict(net=book["equity"]/capital-1, benchmark=previous["benchmark"]/capital-1,
                fees=book["fees"], fills=book["fills"], averageExposure=fmean(exposed),
                attribution={key: round(value, 4) for key, value in attribution.items()},
                rejected=dict(rejected), **matching)


def input_audit(panel, points, rule, snapshots):
    def top(scores):
        return sorted((c for c in scores if scores[c] is not None), key=lambda c: (-scores[c], c))[:rule.slots]

    counts = Counter({key: 0 for key in ("scoreValues", "matchedValues", "topRankFrames", "markedPrices", "differentMarks",
                                         "capturedFrames", "capturedScoreMatches", "missingArchiveBars",
                                         "differentPriceBars", "differentVolumeBars")})
    securities = {code: Counter() for code in panel}
    for point, (_, histories, _, _) in zip(points, frames(panel, points)):
        computed = {code: score(rule, histories[code]) if code in histories else None for code in panel}
        recorded = point["scores"]
        counts["topRankFrames"] += top(computed) == top(recorded)
        for code in computed:
            if code in recorded and recorded[code] is not None:
                counts["scoreValues"] += 1
                counts["matchedValues"] += computed[code] == recorded[code]
                securities[code]["scoreDifferences"] += computed[code] != recorded[code]
            if code in histories and code in point.get("positionValues", {}):
                counts["markedPrices"] += 1
                mark = money(point["holdings"][code] * histories[code][-1].close)
                counts["differentMarks"] += mark != point["positionValues"][code]

        if point["at"] not in snapshots:
            continue
        exact, _, universe = snapshots[point["at"]]
        counts["capturedFrames"] += 1
        counts["capturedScoreMatches"] += {
            code: score(rule, exact[code]) if code in exact else None for code in universe
        } == recorded
        for code, window in exact.items():
            archived = {bar.observed_at: bar for bar in histories.get(code, ())}
            for bar in window:
                ref = archived.get(bar.observed_at)
                if ref is None:
                    counts["missingArchiveBars"] += 1
                    continue
                counts["differentPriceBars"] += any(getattr(ref, f) != getattr(bar, f) for f in ("open", "high", "low", "close"))
                counts["differentVolumeBars"] += ref.volume != bar.volume
    return dict(counts, byCode={code: dict(row) for code, row in securities.items()})


def study(db, panel, rule, capital, first, end):
    account = db.execute("SELECT started FROM paper_account WHERE id=1").fetchone()
    if not account:
        return None
    # The registered account starts in cash. A later arbitrary start would require its initial book.
    points = [json.loads(row[0]) for row in db.execute("""SELECT point FROM paper_point
        WHERE id=1 AND at>=? AND at<=? ORDER BY at""", (account[0], end + "T15:00:00+08:00"))]
    if not points or points[0]["at"][:10] != first:
        return None
    snapshots = decision_inputs.read(db, 1, points[0]["at"], points[-1]["at"])
    archived = replay(panel, points, rule, capital, recorded_scores=False)
    base = replay(panel, points, rule, capital, snapshots=snapshots)
    held = replay(panel, points, rule.model_copy(update={"minimumHoldSessions": 2}), capital, snapshots=snapshots)
    actual = points[-1]["equity"]/capital-1
    return dict(start=points[0]["at"], end=points[-1]["at"], points=len(points), actual=actual,
                fitGap=base["net"]-actual, archivedScores=archived, original=base, minimumHold=held,
                inputAudit=input_audit(panel, points, rule, snapshots))
