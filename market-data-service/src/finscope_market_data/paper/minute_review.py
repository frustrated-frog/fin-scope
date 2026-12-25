"""Reconcile missing decisions, later quote versions, and unaffordable buy orders."""
import json
from collections import Counter, defaultdict
from datetime import date, datetime
from statistics import fmean

from ..forecast.trading_calendar import next_session
from ..overnight.engine import expected_times
from . import (
    decision_inputs,
    minute_acceptance,
    minute_continuity,
    minute_deadlines,
    minute_poll,
    minute_sources,
    tail_model,
)
from .cross_targets import lot
from .engine import (
    COMMISSION_RATE,
    INTERVAL,
    MIN_COMMISSION,
    SELL_TAX,
    SHANGHAI,
    SLIPPAGE,
    money,
)
from .return_targets import has_capacity


def points(db, version, day):
    return [json.loads(raw) for raw, in db.execute("""SELECT point FROM paper_point
        WHERE id=? AND at>=? AND at<? ORDER BY at""", (version, day, day+"Z"))]


def _frames(payloads):
    """Reuse decoded archives. A missing input does not erase the committed ledger point."""
    snapshots = {}
    for at, body in payloads.items():
        if not body or not minute_sources.timestamp(body.get("seen")):
            continue
        ready = minute_sources.timestamp(body.get("ready"))
        if not ready:
            continue
        histories = {code: decision_inputs.review_window(window) for code, window in body["windows"].items()}
        if histories and all(histories.values()):
            snapshots[at] = histories, ready, body["universe"]
    return snapshots


def changes(snapshots, payloads, day):
    first = {}
    prices, volumes = set(), set()
    sources = defaultdict(set)
    for stamp, (histories, _, _) in snapshots.items():
        context = payloads[stamp].get("sources", {})
        for code, bars in histories.items():
            source = context.get(code, {}).get("source_code")
            for bar in bars:
                if bar.observed_at.date().isoformat() != day:
                    continue
                key = (code, bar.observed_at)
                terms = (bar.open, bar.high, bar.low, bar.close, bar.volume)
                previous = first.setdefault(key, terms)
                if terms[:4] != previous[:4]:
                    prices.add(key)
                if terms[4] != previous[4]:
                    volumes.add(key)
                if isinstance(source, str) and source:
                    sources[source].add(key)
    return dict(bars=len(first), priceRevisions=len(prices), volumeRevisions=len(volumes),
                sources={source: len(keys) for source, keys in sources.items()})


def missed_buys(rows, snapshots, tomorrow):
    skipped = []
    seen = set()
    closing = next((histories for at, (histories, _, _) in reversed(snapshots.items()) if at[11:16] == "15:00"), {})
    next_bars = {}
    if tomorrow:
        for _, (histories, _, _) in tomorrow.items():
            for c, window in histories.items():
                if has_capacity(window[-1], lot(c)):
                    next_bars.setdefault(c, window[-1])
    for row in rows:
        histories = snapshots.get(row["at"], ({}, None, None))[0]
        for order in row["events"]:
            if (order["action"], order["side"], order.get("reason")) != ("未成交", "BUY", "可用资金不足一个交易单位"):
                continue
            code = order["code"]
            if code in seen:
                continue
            seen.add(code)
            result = dict(code=code, at=row["at"], budget=order["budget"], oneLot=None, shortfall=None,
                          throughClose=None, nextExit=None)
            if code in histories:
                last = histories[code][-1]
                bid = round(min(last.high, max(last.low, last.open*(1+SLIPPAGE))), 4)
                gross = money(lot(code)*bid)
                one = money(gross+max(MIN_COMMISSION, gross*COMMISSION_RATE))
                result.update(oneLot=one, shortfall=money(max(0., one-order["budget"])),
                              throughClose=closing[code][-1].close/bid-1 if code in closing else None)
                if code in next_bars:
                    sale = tail_model.target_at_exit(code, last, next_bars[code], one)
                    if sale and not sale["unsold"]:
                        result.update(nextExit=sale["target"], exitAt=next_bars[code].observed_at.isoformat())
            skipped.append(result)
    return skipped


def ridge_buys(rows):
    fills = [event for row in rows for event in row["events"] if event["action"] == "成交" and event["side"] == "BUY"]
    if not fills:
        return None
    gross = sum(money(e["quantity"]*e["price"]) for e in fills)
    paid = sum(e["fee"] for e in fills)
    # At the same filled price, measure just the explicit exit commission and tax.
    exit_fees = sum(money(max(MIN_COMMISSION, e["quantity"]*e["price"]*COMMISSION_RATE)
                          + e["quantity"]*e["price"]*SELL_TAX) for e in fills)
    return dict(fills=len(fills), gross=money(gross), entryFees=money(paid), flatExitFees=money(exit_fees),
                flatPriceCost=(paid+exit_fees)/gross)


def order_counts(events):
    fills = [event for event in events if event["action"] == "成交"]
    rejected = Counter(event.get("reason") or "未记载原因" for event in events if event["action"] == "未成交")
    return dict(signals=sum(event["action"] == "信号" for event in events), fills=len(fills),
                rejected=dict(rejected), fees=money(sum(event["fee"] for event in fills)))


def _coverage(batches):
    measured = [p for p in batches if None not in (p["requested"], p["received"], p["current"])]
    if not measured:
        return None
    counts = {field: sum(p[field] for p in measured) for field in ("requested", "received", "current")}
    return {"runs": len(measured), **counts}


def timeline(rows, payloads, polls, clocks, prior, receipts):
    by_clock = {row["at"][11:16]: row for row in rows}
    slots = []
    for clock in clocks:
        point = by_clock.get(clock)
        batches = polls.get(clock, [])
        batch = max(batches, key=lambda row: (
            bool(point and row["account"] and row["account"]["observed"] == point["at"]
                 and row["account"]["outcome"] == minute_poll.AccountOutcome.COMMITTED),
            row["current"] or 0, row["evaluateAt"] is not None, row["started"]), default=None)
        row = dict(at=clock, polls=len(batches), lateBatches=sum(p["batchLate"] is True for p in batches),
                   batch=batch, decision=None, coverage=_coverage(batches),
                   feed=minute_sources.summarize(receipts[p["started"]] for p in batches if p["started"] in receipts))
        if point is not None:
            captured = payloads.get(point["at"])
            ready = minute_sources.timestamp(captured.get("ready")) if captured else None
            age = ready - datetime.fromisoformat(point["at"]) if ready else None
            row["decision"] = dict(**order_counts(point["events"]), reason=point.get("reason"),
                                   readyAt=ready.isoformat() if ready else None,
                                   symbols=len(captured["windows"]) if captured else None,
                                   inputs=minute_sources.decision(captured),
                                   late=age > INTERVAL if age is not None else None,
                                   equity=point["equity"], netChange=money(point["equity"]-prior["equity"]) if prior else None,
                                   previousAt=prior["at"] if prior else None)
            prior = point
        slots.append(row)
    return slots


def source_history(db, day, as_of, companion_key):
    """Trading dates follow polls, ledger points and fully missed sessions, independent of AI proposals."""
    last = as_of.astimezone(SHANGHAI).date().isoformat()
    if day:
        date.fromisoformat(day)
    companion = db.execute("""
        SELECT a.id,a.started FROM paper_account a JOIN paper_version v USING(id) WHERE v.fingerprint=?
        """, (companion_key,)).fetchone()
    days = [d for d, in db.execute("""
        SELECT substr(started,1,10) AS day FROM paper_minute_poll WHERE started<?
        UNION SELECT substr(at,1,10) AS day FROM paper_point WHERE id IN (1,?) AND at<?
        ORDER BY day DESC
        """, (last + "Z", companion[0] if companion else None, last + "Z"))]
    versions = [1, companion[0]] if companion else [1]
    days = minute_acceptance.due_days(db, versions, as_of.astimezone(SHANGHAI), days)
    selected = day or (days[0] if days else None)
    if selected not in days:
        return {"days": days, "audit": None}
    other = companion[0] if companion and companion[1] < selected + "Z" else None
    return {"days": days, "audit": review(db, selected, as_of, comparison_id=other, sources_only=True)}


def _round(row, receipts):
    result = {k: row[k] for k in ("started", "phase", "latest", "requested", "received", "current", "timedOut")}
    result["account"] = row["account"]["outcome"] if row["account"] else None
    receipt = receipts.get(row["started"])
    if receipt is not None:
        result["routes"] = receipt["routes"]
        result["outcomes"] = receipt["outcomes"]
        if "delayedThrough" in receipt:
            result["delayedThrough"] = receipt["delayedThrough"]
    return result


def review(db, day=None, as_of=None, *, comparison_id=None, sources_only=False):
    if day is None:
        day = db.execute("""SELECT substr(max(at),1,10) FROM (
            SELECT max(at) AS at FROM paper_decision_input WHERE id=1 UNION ALL SELECT max(started) FROM paper_minute_poll)
            """).fetchone()[0]
    if not day:
        return None
    rows = points(db, 1, day)
    poll_summary = minute_poll.summary(db, day)
    companion = minute_sources.archives(db, day, comparison_id) if comparison_id and comparison_id != 1 else {}
    comparison = minute_sources.comparison(db, day, comparison_id, snapshots=companion)
    if not sources_only and not rows and not poll_summary["runs"] and not (comparison and comparison["inputs"]):
        return None
    payloads = minute_sources.archives(db, day, 1)
    local = (as_of or datetime.now(SHANGHAI)).astimezone(SHANGHAI)
    cutoff = (local-minute_poll.CLOSE_DELAY).strftime("%H:%M") if day == local.date().isoformat() else "15:00"
    clocks = expected_times(cutoff)
    previous = db.execute("SELECT point FROM paper_point WHERE id=1 AND at<? ORDER BY at DESC LIMIT 1", (day,)).fetchone()
    receipts = minute_sources.read(db, day)
    polls = minute_poll.by_slot(db, day, 1)
    slots = timeline(rows, payloads, polls, clocks, json.loads(previous[0]) if previous else None, receipts)
    audit = {"day": day, "polls": poll_summary, "feed": minute_sources.summarize(receipts.values()),
             "comparison": comparison, "slots": slots}
    if sources_only:
        poll_summary["outsideWindow"] = poll_summary["runs"] - sum(slot["polls"] for slot in slots)
        books = {1: (payloads, rows)}
        if comparison:
            books[comparison_id] = (companion, points(db, comparison_id, day))
        audit["acceptance"] = minute_acceptance.review(db, day, local, audit, polls, receipts, books)
        audit["deadlines"] = minute_deadlines.review(db, day, local)
        for slot in slots:
            slot["rounds"] = [_round(p, receipts) for p in polls.get(slot["at"], ())]
        return audit
    snapshots = _frames(payloads)
    times = {row["at"][11:16] for row in rows}
    batches = minute_continuity.read(db, day, day)
    gaps = []
    for clock in clocks:
        if clock in times:
            continue
        end = datetime.fromisoformat(day + "T" + clock).replace(tzinfo=SHANGHAI)
        item = dict(at=clock, laterAt=None, symbols=0, window=minute_continuity.trace(batches, end))
        for at, (histories, _, _) in snapshots.items():
            if at[11:16] <= clock:
                continue
            cover = sum(any(b.observed_at.date().isoformat() == day and b.observed_at.strftime("%H:%M") == clock
                            for b in window) for window in histories.values())
            if cover:
                item.update(laterAt=payloads[at]["seen"], symbols=cover)
                break
        gaps.append(item)
    next_day = next_session(date.fromisoformat(day))
    following = minute_sources.archives(db, str(next_day), 1) if next_day else {}
    tomorrow = _frames(following)
    attempts = Counter(e["code"] for row in rows for e in row["events"]
                       if e["action"] == "未成交" and e["side"] == "BUY" and e.get("reason") == "可用资金不足一个交易单位")
    missed = missed_buys(rows, snapshots, tomorrow)
    for row in missed:
        row["attempts"] = attempts[row["code"]]
    exits = [row["nextExit"] for row in missed if row["nextExit"] is not None]
    return dict(**audit, snapshots=len(snapshots), incomplete=len(payloads) - len(snapshots),
                incompleteNext=len(following) - len(tomorrow), quoteVersions=changes(snapshots, payloads, day), missing=gaps,
                missed=missed,
                nextDay=str(next_day) if next_day else None,
                missedNet=fmean(exits) if exits else None, ridge=ridge_buys(points(db, 3, day)))
