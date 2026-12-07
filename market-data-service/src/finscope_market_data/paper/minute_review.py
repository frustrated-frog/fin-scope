"""Reconcile missing decisions, later quote versions, and unaffordable buy orders."""
from collections import Counter, defaultdict
from datetime import date, datetime
import json
from statistics import fmean
from zlib import decompress

from ..forecast.trading_calendar import next_session
from ..overnight.engine import expected_times
from . import decision_inputs, minute_poll, tail_model
from .cross_targets import lot
from .engine import COMMISSION_RATE, MIN_COMMISSION, SELL_TAX, SLIPPAGE, money
from .return_targets import has_capacity


def points(db, version, day):
    return [json.loads(raw) for raw, in db.execute("""SELECT point FROM paper_point
        WHERE id=? AND at>=? AND at<? ORDER BY at""", (version, day, day+"Z"))]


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
                if source:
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


def review(db, day=None):
    day = day or db.execute("SELECT substr(max(at),1,10) FROM paper_decision_input WHERE id=1").fetchone()[0]
    if not day:
        return None
    rows = points(db, 1, day)
    snapshots = decision_inputs.read(db, 1, day, day+"Z")
    if not rows or not snapshots:
        return None
    payloads = {at: json.loads(decompress(payload)) for at, payload in db.execute("""SELECT at,payload FROM paper_decision_input
        WHERE id=1 AND at>=? AND at<?""", (day, day+"Z"))}
    times = {row["at"][11:16] for row in rows}
    gaps = []
    for clock in expected_times(rows[-1]["at"][11:16]):
        if clock in times:
            continue
        item = dict(at=clock, laterAt=None, symbols=0)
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
    tomorrow = decision_inputs.read(db, 1, str(next_day), str(next_day)+"Z") if next_day else {}
    attempts = Counter(e["code"] for row in rows for e in row["events"]
                       if e["action"] == "未成交" and e["side"] == "BUY" and e.get("reason") == "可用资金不足一个交易单位")
    missed = missed_buys(rows, snapshots, tomorrow)
    for row in missed:
        row["attempts"] = attempts[row["code"]]
    exits = [row["nextExit"] for row in missed if row["nextExit"] is not None]
    return dict(day=day, snapshots=len(snapshots), quoteVersions=changes(snapshots, payloads, day), missing=gaps,
                polls=minute_poll.summary(db, day), missed=missed, nextDay=str(next_day) if next_day else None,
                missedNet=fmean(exits) if exits else None, ridge=ridge_buys(points(db, 3, day)))
