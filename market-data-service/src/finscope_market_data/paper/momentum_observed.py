"""Replay frozen momentum rules on the original account's observed decision schedule."""
from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from hashlib import sha256
import json
from math import isfinite
from statistics import fmean, median

from . import cross_targets, decision_inputs, minute_archive_audit, return_targets, signal_diagnostics
from .engine import ENGINE, EntryAllocation, INTERVAL, advance, money, new_book, score, unfilled_reason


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


def replay(panel, points, rule, capital, *, recorded_scores=True, snapshots=None, exit_policy=None, allocation=None):
    book = new_book(capital)
    attribution = Counter()
    rejected = Counter()
    matching = Counter()
    trading = Counter()
    exposed = []
    held_counts = []
    concentrations = []
    previous = dict(equity=capital, benchmark=capital, holdings={})
    marked = {}
    for observed, (at, histories, announced, visible) in zip(points, frames(panel, points)):
        snapshot = (snapshots or {}).get(observed["at"])
        universe = list(panel)
        if snapshot:
            histories, announced, universe = snapshot
            visible = set(histories)
        ranked_engine = observed.get("rankedEngine", ENGINE)
        if recorded_scores and not snapshot:
            # The rule's score is independent of holdings. Both exit variants can use the same stored rankings.
            observed_scores = {code: observed["scores"].get(code) if code in histories else None for code in panel}
            current = advance(book, rule, histories, at, announced, capital, universe=list(panel),
                              decide=lambda *_: (None, observed_scores), classic_exit=exit_policy, entry_allocation=allocation, ranked_engine=ranked_engine)
        else:
            current = advance(book, rule, histories, at, announced, capital, universe=universe,
                              classic_exit=exit_policy, entry_allocation=allocation, ranked_engine=ranked_engine)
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
        for event in fills:
            shares = event["quantity"] * (1 if event["side"] == "BUY" else -1)
            trading["grossTurnover"] += abs(shares) * event["price"]
            trading["openToMark"] += shares * (updated[event["code"]] - event["executionOpen"])
            trading["openingSlippage"] += shares * (event["executionOpen"] - event["price"])
        fees = sum(e["fee"] for e in fills)
        attribution.update(dict(exposure=exposure - pool_change, selection=carry - exposure,
                                tradeToMark=fills_to_mark, fees=-fees,
                                residual=current["equity"] - previous["equity"] - carry - fills_to_mark + fees))
        positions = [qty * updated[code] for code, qty in current["holdings"].items()]
        invested_now = sum(positions)
        exposed.append(invested_now / current["equity"])
        held_counts.append(len(positions))
        if invested_now:
            concentrations.append(sum((value/invested_now)**2 for value in positions))
        previous, marked = current, updated
    return dict(net=book["equity"]/capital-1, benchmark=previous["benchmark"]/capital-1,
                fees=book["fees"], fills=book["fills"], averageExposure=fmean(exposed), holdingsMean=fmean(held_counts),
                concentration=fmean(concentrations) if concentrations else None,
                attribution={key: round(value, 4) for key, value in attribution.items()},
                rejected=dict(rejected), trading={k: money(v) for k, v in trading.items()}, **matching)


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


def tradable_equal(panel, points, capital, snapshots):
    """Buy the original pool once at equal target weights, sharing the real observation clock."""
    book = new_book(capital)
    weights = {code: 1/len(panel) for code in panel}
    announced = None
    attempted = False
    exposure = []
    for observed, (at, history, ready, _) in zip(points, frames(panel, points)):
        if observed["at"] in snapshots:
            history, ready, _ = snapshots[observed["at"]]
        bars = {code: rows[-1] for code, rows in history.items() if not getattr(rows[-1], "estimated_volume", False)}
        if announced is None:
            announced = ready
        elif not attempted and announced <= at-INTERVAL:
            cross_targets.trade(book, weights, bars, at, quote=lambda bar: bar.open,
                                capacity=lambda bar: (int(bar.volume*.05), "本根成交量不足一手"),
                                reject=lambda order, bar, end: unfilled_reason(dict(order, available=announced.isoformat()), bar, end),
                                bounds=lambda bar: (bar.low, bar.high))
            attempted = True
        for code in book["positions"].keys() & bars.keys():
            book["positions"][code]["price"] = bars[code].close
        value = sum(p["price"] * sum(q for _, q in p["lots"]) for p in book["positions"].values())
        book["equity"] = money(book["cash"] + value)
        exposure.append(value/book["equity"])
    return dict(net=book["equity"]/capital-1, fills=book["fills"], holdings=len(book["positions"]),
                fees=book["fees"], averageExposure=fmean(exposure))


def score_evidence(panel, points, rule, snapshots):
    times = sorted({bar.observed_at for rows in panel.values() for bar in rows})
    index = {at: i for i, at in enumerate(times)}
    code_index = {code: i for i, code in enumerate(panel)}
    labels = dict(return_targets.trading_targets(panel, times, list(panel)))["intraday_first_sell"]
    groups = {}
    for point in points:
        at = datetime.fromisoformat(point["at"])
        if at not in index:
            continue
        scores = point["scores"]
        if point["at"] in snapshots:
            history, _, _ = snapshots[point["at"]]
            scores = {code: score(rule, rows) for code, rows in history.items()}
        groups[point["at"]] = [(code, value, float(labels[index[at], code_index[code]]))
                               for code, value in scores.items() if value is not None and code in code_index]
    measured = {}
    counts = Counter()
    opportunities = defaultdict(list)
    observed_times = [datetime.fromisoformat(point["at"]) for point in points]
    for point in points:
        for event in point["events"]:
            if event["side"] != "BUY" or event["action"] not in ("成交", "未成交"):
                continue
            why = "买入成交" if event["action"] == "成交" else event["reason"]
            counts[why] += 1
            issued = datetime.fromisoformat(event["available"])
            i = bisect_right(observed_times, issued)-1
            code = event["code"]
            if i < 0 or issued.date() != observed_times[i].date() or observed_times[i] not in index or code not in code_index:
                continue
            value = float(labels[index[observed_times[i]], code_index[code]])
            if isfinite(value):
                opportunities[why].append(value)
    for why, count in counts.items():
        rows = opportunities[why]
        measured[why] = dict(count=count, labeled=len(rows), mean=fmean(rows) if rows else None)
    return signal_diagnostics.compare(groups), measured


def configuration_study(panel, points, rule, capital, snapshots):
    ranked_limit = min(rule.slots*2, len(panel))
    weight = 1 / rule.slots
    half = max(1, rule.slots//2)

    def run(control, funds=capital):
        arm = replay(panel, points, rule, funds, snapshots=snapshots, allocation=control)
        return {**{key: arm[key] for key in ("net", "fees", "fills", "averageExposure", "holdingsMean", "concentration", "rejected")},
                "capital": funds, "rankLimit": control.candidate_limit,
                "holdingLimit": control.holdings, "budgetWeight": control.budget_weight}

    configs = {"原配置": EntryAllocation(rule.slots, rule.slots, weight),
               "仅扩大候选范围": EntryAllocation(rule.slots, ranked_limit, weight),
               "仅减少持仓上限": EntryAllocation(half, rule.slots, weight),
               "仅提高单股预算": EntryAllocation(rule.slots, rule.slots, 1/half)}
    results = {name: run(control) for name, control in configs.items()}
    results["仅提高本金"] = run(configs["原配置"], capital*10)
    reference = results["仅扩大候选范围"]
    samples = []
    budget_weights = [weight*scale for scale in (1., 1.1, 1.2, 1.3, 1.4)]
    for budget_weight in budget_weights:
        for seed in range(12):
            def priority(at, code):
                return sha256(f"{seed}:{at.date()}:{code}".encode()).hexdigest()

            arm = run(EntryAllocation(rule.slots, ranked_limit, budget_weight, priority))
            samples.append(dict(seed=seed, **arm))
    close = [r for r in samples if abs(r["averageExposure"]-reference["averageExposure"]) <= .05
             and abs(r["holdingsMean"]-reference["holdingsMean"]) <= .5]
    nets = [r["net"] for r in close]
    return dict(arms=results, ranked=reference, sampleCount=len(samples), matchedSamples=len(close),
                sampleMedian=median(nets) if nets else None, low=min(nets) if nets else None, high=max(nets) if nets else None,
                budgetWeights=budget_weights, samples=samples)


def study(db, panel, rule, capital, first, end, *, replacement=None, archive_root=None):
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
    compare = {"整手等权买入持有": tradable_equal(panel, points, capital, snapshots)}
    for label, test_rule, cash in (("仅本金×10", rule, capital*10),
                                  ("仅持仓数减半", rule.model_copy(update={"slots": max(1, rule.slots//2)}), capital),
                                  ("仅降低入场阈值", rule.model_copy(update={"entry": (rule.entry+rule.exit)/2}), capital)):
        arm = replay(panel, points, test_rule, cash, snapshots=snapshots)
        compare[label] = {key: arm[key] for key in ("net", "fees", "fills", "averageExposure")}
    if replacement is not None:
        arm = replay(panel, points, rule, capital, snapshots=snapshots, exit_policy=replacement)
        compare["仅更强候选才换仓"] = {key: arm[key] for key in ("net", "fees", "fills", "averageExposure")}
    evidence, missed = score_evidence(panel, points, rule, snapshots)
    return dict(start=points[0]["at"], end=points[-1]["at"], points=len(points), actual=actual,
                fitGap=base["net"]-actual, archivedScores=archived, original=base, minimumHold=held,
                inputAudit=input_audit(panel, points, rule, snapshots), comparisons=compare,
                minuteArchives=minute_archive_audit.study(archive_root, panel, points) if archive_root else None,
                scoreEvidence=evidence, missedEntry=missed,
                allocations=configuration_study(panel, points, rule, capital, snapshots))
