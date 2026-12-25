"""Measure the original momentum ranking, then vary only entry priority on matched cash books."""

from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from statistics import fmean

from scipy.stats import spearmanr

from . import forward_attribution
from . import momentum_trial as trial
from .engine import (
    INTERVAL,
    EntryAllocation,
    Rule,
    advance,
    has_matching_window,
    new_book,
    ranked_codes,
    score_parts,
)

PROTOCOL = "momentum-entry-ranking-v1"
BASE = "original"


class Horizon(StrEnum):
    SIX = "bars6"
    TWELVE = "bars12"
    NEXT = "nextClose"
    SECOND = "secondClose"


@dataclass
class Frame:
    at: datetime
    ready: datetime
    opens: dict[str, float]
    closes: dict[str, float]
    scores: dict[str, float | None]
    picks: dict[str, list[str]]
    point: dict


def _priorities(rule, histories, universe):
    parts = {c: score_parts(rule, h) for c, h in histories.items()}
    valid = {c: values for c, values in parts.items() if values is not None}
    scores = {c: round(sum(valid[c]), 8) if c in valid else None for c in universe}
    alternatives = {BASE: None}
    for i, term in enumerate(rule.terms):
        alternatives[term.feature] = {c: round(sum(v[:i] + v[i + 1 :]), 8) for c, v in valid.items()}
    return scores, alternatives


def replay_entries(spec, rows, previous, rule, audit):
    names = [BASE, *(t.feature for t in rule.terms)]
    if len(names) != len(set(names)) or len(spec["codes"]) < max(5, 2 * rule.slots):
        raise ValueError("选股复验需要独立的因子与互不重叠的高低分组")
    books = {name: new_book(spec["capital"]) for name in names}
    curves = {name: [] for name in names}
    frames = []
    for record, clock in trial.decision_frames(spec, rows, previous):
        histories = clock["histories"]
        scores, priorities = _priorities(rule, histories, clock["universe"])
        if scores != record["scores"]:
            raise ValueError(f"{record['at']} 选股评分与原记录不一致")
        picks = {}
        for name, priority in priorities.items():
            ranking = ranked_codes(scores, entry=rule.entry, entry_scores=priority)
            picks[name] = [c for c in ranking[: rule.slots] if scores[c] >= rule.entry]
            allocation = (
                None
                if name == BASE
                else EntryAllocation(rule.slots, rule.slots, 1 / rule.slots, entry_scores=priority)
            )
            point = advance(
                books[name],
                rule,
                **clock,
                entry_allocation=allocation,
                decide=lambda *_, values=scores: (None, values),
            )
            forward_attribution.record_marks(books[name], point)
            if audit and name == BASE:
                trial.verify_hold(record, point)
            curves[name].append(point)
        frames.append(
            Frame(
                clock["end"],
                clock["available"],
                {c: v[-1].open for c, v in histories.items()},
                {c: v[-1].close for c, v in histories.items()},
                scores,
                picks,
                curves[BASE][-1],
            )
        )
    return frames, curves


def _entry(frame, times):
    # Same availability and expiry checks as advance(). Never use the signal bar's open.
    i = bisect_left(times, frame.ready + INTERVAL)
    if i < len(times) and times[i].date() == frame.at.date() and times[i] - frame.ready <= 2 * INTERVAL:
        return i
    return None


def _end(at, horizon, days):
    day, clock = at.date().isoformat(), at.strftime("%H:%M")
    if horizon in (Horizon.SIX, Horizon.TWELVE):
        slot = trial.CLOCKS.index(clock) + (6 if horizon == Horizon.SIX else 12)
        if slot < len(trial.CLOCKS):
            return day, trial.CLOCKS[slot]
    else:
        index = days.index(day) + (1 if horizon == Horizon.NEXT else 2)
        if index < len(days):
            return days[index], "15:00"
    return None


def _matches(frame, entry):
    issued = {
        e["code"]
        for e in frame.point["events"]
        if e["action"] == "信号" and e["side"] == "BUY" and datetime.fromisoformat(e["available"]) == frame.ready
    }
    return {
        e["code"]: e
        for e in entry.point["events"]
        if e["code"] in issued
        and e["side"] == "BUY"
        and e["action"] in ("成交", "未成交")
        and datetime.fromisoformat(e["available"]) == frame.ready
    }


def _status(point, code, order):
    if order:
        return "买入成交" if order["action"] == "成交" else order["reason"]
    if code in point["holdings"]:
        return "已有持仓"
    if code in point.get("entryCashBlocks", {}):
        return "委托预算不足一手"
    return "无对应买入成交"


def _measure(frame, entry, closing, orders):
    high = frame.picks[BASE]
    low = ranked_codes(frame.scores)[-len(high) :]
    returns = {c: closing[c] / entry.opens[c] - 1 for c in frame.scores}
    pool = fmean(returns.values())
    top = fmean(returns[c] for c in high)
    bottom = fmean(returns[c] for c in low)
    signal = {c: closing[c] / frame.closes[c] - 1 for c in frame.scores}
    # Use the same opening marks for selected and filled names to isolate stock selection from slippage.
    bought = [c for c in high if c in orders and orders[c]["action"] == "成交"]
    ic = None
    if len(set(frame.scores.values())) > 1 and len(set(returns.values())) > 1:
        ic = float(spearmanr(list(frame.scores.values()), list(returns.values())).statistic)
    return {
        "top": top,
        "pool": pool,
        "bottom": bottom,
        "gap": top - pool,
        "spread": top - bottom,
        "signalGap": fmean(signal[c] for c in high) - fmean(signal.values()),
        "ic": ic,
        "buyGap": fmean(returns[c] for c in bought) - pool if bought else None,
        "matchedGap": top - pool if bought else None,
        **{key: fmean(returns[c] for c in names) - top for key, names in frame.picks.items() if key != BASE},
    }


def _mean(rows):
    result = {}
    for key in rows[0]:
        values = [row[key] for row in rows if row[key] is not None]
        result[key] = fmean(values) if values else None
    return result


def diagnose(frames, days):
    times = [frame.at for frame in frames]
    quotes = {(t.date().isoformat(), t.strftime("%H:%M")): f.closes for t, f in zip(times, frames)}
    coverage = Counter()
    samples = {h: defaultdict(list) for h in Horizon}
    matches = {h: [] for h in Horizon}
    omissions = {h: Counter() for h in Horizon}
    for frame in frames:
        if None in frame.scores.values():
            coverage["partial"] += 1
            continue
        if not frame.picks[BASE]:
            coverage["noPick"] += 1
            continue
        if frame.ready.date() != frame.at.date() or not has_matching_window(frame.ready):
            coverage["closed"] += 1
            continue
        i = _entry(frame, times)
        if i is None or frames[i].opens.keys() != frame.scores.keys():
            coverage["noOpen"] += 1
            continue
        coverage["eligible"] += 1
        entry = frames[i]
        orders = _matches(frame, entry)
        for horizon in Horizon:
            key = _end(frame.at, horizon, days)
            if key is None or key < (times[i].date().isoformat(), times[i].strftime("%H:%M")):
                omissions[horizon]["outside"] += 1
                continue
            closing = quotes.get(key)
            if not closing or closing.keys() != frame.scores.keys():
                omissions[horizon]["missing"] += 1
                continue
            measured = _measure(frame, entry, closing, orders)
            samples[horizon][frame.at.date().isoformat()].append(measured)
            if measured["buyGap"] is not None:
                matches[horizon].append(
                    {
                        "at": frame.at.isoformat(),
                        "ready": frame.ready.isoformat(),
                        "openAt": (entry.at - INTERVAL).isoformat(),
                        "end": " ".join(key),
                        "pool": measured["pool"],
                        "members": [
                            {
                                "code": c,
                                "score": frame.scores[c],
                                "open": entry.opens[c],
                                "close": closing[c],
                                "status": _status(frame.point, c, orders.get(c)),
                                "quantity": orders.get(c, {}).get("quantity", 0),
                            }
                            for c in frame.picks[BASE]
                        ],
                    }
                )
    results = {}
    for horizon, by_day in samples.items():
        daily = {day: _mean(rows) for day, rows in by_day.items()}
        results[horizon] = {
            **omissions[horizon],
            "frames": sum(len(rows) for rows in by_day.values()),
            "positiveDays": sum(r["gap"] > 0 for r in daily.values()),
            "buyFrames": len(matches[horizon]),
            "matches": matches[horizon],
            "buyDays": sum(r["buyGap"] is not None for r in daily.values()),
            "icDays": sum(r["ic"] is not None for r in daily.values()),
            "average": _mean(list(daily.values())) if daily else None,
            "days": [
                {
                    "date": day,
                    "frames": len(by_day[day]),
                    "buyFrames": sum(r["buyGap"] is not None for r in by_day[day]),
                    **v,
                }
                for day, v in daily.items()
            ],
        }
    return dict(coverage), results


def _buys(point):
    return sorted(
        (e["code"], e["quantity"]) for e in point["events"] if e["action"] == "成交" and e["side"] == "BUY"
    )


def _account(points, control, frames, capital, name):
    if set(points[-1]["holdings"]).intersection(points[-1]["stale"]):
        raise ValueError("选股复验期末持仓缺少当时估值")
    summary = trial.metrics(points, None, capital)
    return {
        **{key: summary[key] for key in ("net", "pnl", "beforeFees", "fees", "fills", "drawdown", "stocks")},
        "changedRanks": sum(f.picks[BASE] != f.picks[name] for f in frames),
        "changedBuys": sum(_buys(p) != _buys(q) for p, q in zip(points, control)),
        "buyCount": sum(len(_buys(p)) for p in points),
        "bought": sorted({code for p in points for code, _ in _buys(p)}),
        "exposure": fmean(sum(p["positionValues"].values()) / p["equity"] for p in points),
    }


def study(spec, rows, previous, first, *, audit):
    rule = Rule.model_validate(spec["rule"])
    if rule.minimumHoldSessions != 2 or spec["capital"] <= 0 or len(set(spec["codes"])) != len(spec["codes"]):
        raise ValueError("需要有效的两交易日最短持有版本")
    frames, curves = replay_entries(spec, rows, previous, rule, audit)
    if not frames or frames[-1].at.strftime("%H:%M") != "15:00" or frames[0].at.date().isoformat() < first:
        raise ValueError("等待选股复验区间的收盘快照")
    days = trial.sessions(first, frames[-1].at.date().isoformat())
    coverage, horizons = diagnose(frames, days)
    return {
        "first": first,
        "end": days[-1],
        "expected": len(days) * len(trial.CLOCKS),
        "observed": len(frames),
        "slots": rule.slots,
        "entry": rule.entry,
        "terms": [t.model_dump() for t in rule.terms],
        "coverage": coverage,
        "horizons": horizons,
        "accounts": {
            name: _account(points, curves[BASE], frames, spec["capital"], name) for name, points in curves.items()
        },
    }
