"""Isolate later quote revisions from execution prices on an observed decision clock."""
from collections import Counter
from copy import deepcopy
from datetime import datetime
import json

from . import decision_inputs
from .engine import ENGINE, advance, money, new_book, score, sellable_shares, settle_fill


def latest_inputs(db, version, cutoff):
    # Query at most one observed session at a time. Decision time and quote readiness are separate clocks.
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='paper_decision_input'").fetchone():
        return []
    days = db.execute("""SELECT DISTINCT substr(at,1,10) FROM paper_decision_input
        WHERE id=? AND at<=? ORDER BY 1 DESC""", (version, cutoff.isoformat()))
    for day, in days:
        rows = db.execute("""SELECT d.at,d.payload,p.point FROM paper_decision_input d
            JOIN paper_point p ON p.id=d.id AND p.at=d.at
            WHERE d.id=? AND d.at>=? AND d.at<=? ORDER BY d.at""", (version, day, min(day+"Z", cutoff.isoformat())))
        frames = []
        for stamp, payload, point in rows:
            histories, ready, universe = decision_inputs.decode(payload)
            if ready <= cutoff:
                frames.append((datetime.fromisoformat(stamp), histories, ready, universe, json.loads(point)))
        if frames:
            return frames
    return []


def opening_book(db, version, capital, day):
    """Recover the prior lots and costs from settled fills, and reconcile to the last account mark."""
    prior = db.execute("SELECT point FROM paper_point WHERE id=? AND at<? ORDER BY at DESC LIMIT 1",
                       (version, day)).fetchone()
    book = new_book(capital)
    if not prior:
        return book
    last = json.loads(prior[0])
    history = db.execute("""SELECT p.at,e.value FROM paper_point p,json_each(p.point,'$.events') e
        WHERE p.id=? AND p.at<? AND json_extract(e.value,'$.action')='成交' ORDER BY p.at,e.key""", (version, day))
    for stamp, payload in history:
        trade = json.loads(payload)
        code, side, qty = trade["code"], trade["side"], trade["quantity"]
        if side == "SELL" and sellable_shares(book["positions"].get(code, {}), stamp[:10]) < qty:
            return None
        settle_fill(book, code, side, stamp[:10], qty, money(qty * trade["price"]), trade["fee"])
    holdings = {c: sum(q for _, q in pos["lots"]) for c, pos in book["positions"].items()}
    values = last.get("positionValues", {})
    if (last.get("cash") != book["cash"] or last.get("holdings") != holdings or holdings.keys() - values.keys()
            or money(book["cash"] + sum(values.values())) != last.get("equity")):
        return None
    for code, qty in holdings.items():
        book["positions"][code].update(price=values[code]/qty, pricedAt=last["at"])
    # Any outstanding prior-session orders expire before today's first signal.
    book.update(equity=last["equity"], last=last["at"], fees=0., fills=0)
    return book


def buy_orders(point):
    return [(e["code"], e["budget"]) for e in point["events"] if e["action"] == "信号" and e["side"] == "BUY"]


def fills(point):
    return [(e["code"], e["side"], e["quantity"], e["price"], e["fee"]) for e in point["events"] if e["action"] == "成交"]


def compare(rule, capital, frames, *, opening=None):
    if not frames:
        return None
    final = {}
    for _, histories, _, _, _ in sorted(frames, key=lambda row: row[2]):
        for code, window in histories.items():
            final.update({(code, bar.observed_at): bar for bar in window})

    initial = new_book(capital) if opening is None else opening
    original, revised = deepcopy(initial), deepcopy(initial)
    counts = Counter(dict(scorePairs=0, changedScores=0, recordedMatches=0, changedRanks=0, changedMembers=0,
                          changedBuys=0, changedFills=0, ledgerMatches=0))
    for at, quotes, ready, universe, recorded in frames:
        ranked_engine = recorded.get("rankedEngine", ENGINE)
        left = advance(original, rule, quotes, at, ready, capital, universe=universe, ranked_engine=ranked_engine)
        scores = {code: score(rule, [final[code, bar.observed_at] for bar in quotes[code]]) if code in quotes else None
                  for code in universe}
        right = advance(revised, rule, quotes, at, ready, capital, universe=universe, decide=lambda *_: (None, scores),
                        ranked_engine=ranked_engine)
        counts["recordedMatches"] += left["scores"] == recorded["scores"]
        for code, old_score in left["scores"].items():
            if old_score is not None or scores[code] is not None:
                counts["scorePairs"] += 1
                counts["changedScores"] += old_score != scores[code]
        tops = [sorted((c for c, v in p["scores"].items() if v is not None),
                       key=lambda c: (-p["scores"][c], c))[:rule.slots] for p in (left, right)]
        counts["changedRanks"] += tops[0] != tops[1]
        counts["changedMembers"] += set(tops[0]) != set(tops[1])
        original_buys, original_fills = buy_orders(left), fills(left)
        counts["changedBuys"] += original_buys != buy_orders(right)
        counts["changedFills"] += original_fills != fills(right)
        if opening is not None:
            counts["ledgerMatches"] += (all(left[k] == recorded.get(k) for k in ("scores", "cash", "equity", "holdings"))
                                       and original_buys == buy_orders(recorded) and original_fills == fills(recorded))
    arms = {name: dict(net=book["equity"]/initial["equity"]-1, equity=book["equity"], fees=book["fees"], fills=book["fills"])
            for name, book in (("当时行情", original), ("后续修订", revised))}
    return dict(start=frames[0][0].isoformat(), end=frames[-1][0].isoformat(),
                knownAt=max(r[2] for r in frames).isoformat(), points=len(frames), slots=rule.slots,
                capital=capital, arms=arms, **counts)


def study(db, version, rule, capital, cutoff):
    frames = latest_inputs(db, version, cutoff)
    result = compare(rule, capital, frames)
    if result is None:
        return None
    day = result["start"][:10]
    opening = opening_book(db, version, capital, day)
    actual_points = db.execute("SELECT count(*) FROM paper_point WHERE id=? AND at BETWEEN ? AND ?",
                               (version, day, result["end"])).fetchone()[0]
    if opening is None or actual_points != len(frames):
        result["accountReplay"] = dict(status="缺少可对账的期初权益或当日决策输入")
    else:
        replay = compare(rule, capital, frames, opening=opening)
        matched = replay["ledgerMatches"]
        if matched == actual_points:
            result["accountReplay"] = dict(status="逐点对账一致", points=actual_points, matched=matched,
                initialCash=opening["cash"], initialEquity=opening["equity"], initialHoldings=len(opening["positions"]),
                changedBuys=replay["changedBuys"], changedFills=replay["changedFills"], arms=replay["arms"])
        else:
            result["accountReplay"] = dict(status="当时行情回放与原账本存在差异", points=actual_points, matched=matched)
    return result
