"""Isolate later quote revisions from execution prices on an observed decision clock."""
from collections import Counter
from datetime import datetime
import json

from . import decision_inputs
from .engine import advance, new_book, score


def latest_inputs(db, version, cutoff):
    # Query at most one observed session at a time. Decision time and quote readiness are separate clocks.
    days = db.execute("""SELECT DISTINCT substr(at,1,10) FROM paper_decision_input
        WHERE id=? AND at<=? ORDER BY 1 DESC""", (version, cutoff.isoformat()))
    for day, in days:
        rows = db.execute("""SELECT d.at,d.payload,json_extract(p.point,'$.scores') FROM paper_decision_input d
            JOIN paper_point p ON p.id=d.id AND p.at=d.at
            WHERE d.id=? AND d.at>=? AND d.at<=? ORDER BY d.at""", (version, day, min(day+"Z", cutoff.isoformat())))
        frames = []
        for stamp, payload, scores in rows:
            histories, ready, universe = decision_inputs.decode(payload)
            if ready <= cutoff:
                frames.append((datetime.fromisoformat(stamp), histories, ready, universe, json.loads(scores)))
        if frames:
            return frames
    return []


def compare(rule, capital, frames):
    if not frames:
        return None
    final = {}
    for _, histories, _, _, _ in sorted(frames, key=lambda row: row[2]):
        for code, window in histories.items():
            final.update({(code, bar.observed_at): bar for bar in window})

    original, revised = new_book(capital), new_book(capital)
    counts = Counter(dict(scorePairs=0, changedScores=0, recordedMatches=0, changedRanks=0, changedMembers=0,
                          changedBuys=0, changedFills=0))
    for at, quotes, ready, universe, recorded in frames:
        left = advance(original, rule, quotes, at, ready, capital, universe=universe)
        scores = {code: score(rule, [final[code, bar.observed_at] for bar in quotes[code]]) if code in quotes else None
                  for code in universe}
        right = advance(revised, rule, quotes, at, ready, capital, universe=universe, decide=lambda *_: (None, scores))
        counts["recordedMatches"] += left["scores"] == recorded
        for code, initial in left["scores"].items():
            if initial is not None or scores[code] is not None:
                counts["scorePairs"] += 1
                counts["changedScores"] += initial != scores[code]
        tops = [sorted((c for c, v in p["scores"].items() if v is not None),
                       key=lambda c: (-p["scores"][c], c))[:rule.slots] for p in (left, right)]
        counts["changedRanks"] += tops[0] != tops[1]
        counts["changedMembers"] += set(tops[0]) != set(tops[1])
        buys = [[e["code"] for e in p["events"] if e["action"] == "信号" and e["side"] == "BUY"] for p in (left, right)]
        counts["changedBuys"] += buys[0] != buys[1]
        fills = [[(e["code"], e["side"], e["quantity"], e["price"]) for e in p["events"] if e["action"] == "成交"]
                 for p in (left, right)]
        counts["changedFills"] += fills[0] != fills[1]
    arms = {name: dict(net=book["equity"]/capital-1, equity=book["equity"], fees=book["fees"], fills=book["fills"])
            for name, book in (("当时行情", original), ("后续修订", revised))}
    return dict(start=frames[0][0].isoformat(), end=frames[-1][0].isoformat(),
                knownAt=max(r[2] for r in frames).isoformat(), points=len(frames), slots=rule.slots,
                capital=capital, arms=arms, **counts)
