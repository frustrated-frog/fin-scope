"""Matched five-minute replays on the actual decision clock of the hold-two experiment."""

import json
from collections import Counter
from datetime import date, datetime, timedelta
from enum import StrEnum
from itertools import pairwise
from math import isfinite

from ..forecast.trading_calendar import next_session, previous_session
from ..overnight.engine import expected_times
from . import decision_inputs, forward_attribution
from .engine import (
    ENGINE,
    RANKED_CASH_ENGINE,
    RANKED_ENGINE,
    SHANGHAI,
    EntryAllocation,
    Rule,
    advance,
    minimum_hold_ready,
    money,
    new_book,
)

PROTOCOL = "momentum-exit-reentry-v1"
EARLY = "未满两日，原退出信号且低于含买费成本"
REGULAR = "得分降至退出阈值"
CLOCKS = expected_times("15:00")
WINDOW = 3


class Arm(StrEnum):
    ORIGINAL = "original"
    HOLD = "hold"
    EARLY = "early"
    LOCK = "lock"
    BOTH = "both"


def loss_exit(code, _value, _scores, book, histories, at):
    """Called only at the original score exit. The engine still checks T+1 and actual execution."""
    position = book["positions"][code]
    if minimum_hold_ready(position, at.date(), 2):
        return REGULAR
    shares = sum(qty for _, qty in position["lots"])
    if money(histories[code][-1].close * shares) < position["cost"]:
        return EARLY
    return None


def sessions(first, last):
    day = date.fromisoformat(first)
    result = [first]
    while result[-1] < last:
        day = next_session(day)
        if day is None or str(day) > last:
            raise ValueError("交易日历无法覆盖动量复验区间")
        result.append(str(day))
    return result


def _check_frame(at, histories, ready, universe, codes):
    if (
        at.tzinfo is None
        or at.astimezone(SHANGHAI) != at.replace(tzinfo=SHANGHAI)
        or at.strftime("%H:%M") not in CLOCKS
        or at.second
        or at.microsecond
        or ready.tzinfo is None
        or ready < at
        or universe != codes
        or not histories
        or not histories.keys() <= set(codes)
    ):
        raise ValueError("动量复验的决策时刻或股票池与冻结条件不符")
    for bars in histories.values():
        if (
            not bars
            or bars[-1].observed_at != at
            or any(b.observed_at.tzinfo is None for b in bars)
            or any(a.observed_at >= b.observed_at for a, b in pairwise(bars))
            or not all(
                0 < b.low <= min(b.open, b.close) <= max(b.open, b.close) <= b.high
                and all(isfinite(x) for x in (b.open, b.close, b.high, b.low, b.volume))
                and b.volume >= 0
                for b in bars
            )
        ):
            raise ValueError("五分钟快照含缺失、乱序或越过当前决策的行情")


def verify_hold(record, hold):
    if any(
        hold[field] != record[field]
        for field in ("equity", "cash", "holdings", "events", "scores", "stale", "positionValues", "benchmark")
    ):
        raise ValueError(f"{record['at']} 最短持有回放与原账不一致")


def _step(arm, book, sold, original, hold, clock, scores):
    early = arm in (Arm.EARLY, Arm.BOTH)
    rule = original if early or arm == Arm.ORIGINAL else hold
    allocation = None
    if arm in (Arm.LOCK, Arm.BOTH):
        # The match happens before ranking. Include pre-match positions so a sale on this bar
        # also blocks immediate re-entry, without promoting a lower-ranked candidate.
        blocked = frozenset(sold | book["positions"].keys())
        allocation = EntryAllocation(rule.slots, rule.slots, 1 / rule.slots, blocked_buys=blocked)
    current = advance(
        book,
        rule,
        **clock,
        entry_allocation=allocation,
        classic_exit=loss_exit if early else None,
        decide=(lambda *_: (None, scores)) if scores is not None else None,
    )
    forward_attribution.record_marks(book, current)
    for event in current["events"]:
        if event["action"] == "成交" and event["side"] == "SELL":
            sold.add(event["code"])
    return current


def decision_frames(spec, rows, previous):
    """Validate the shared decision clock before passing any frame to a replay."""
    for stamp, raw, payload in rows:
        if not payload:
            raise ValueError(f"{stamp} 缺少决策输入，不能用修订行情替代")
        record = json.loads(raw)
        at = datetime.fromisoformat(stamp)
        histories, ready, universe = decision_inputs.decode(payload)
        _check_frame(at, histories, ready, universe, spec["codes"])
        engine = record.get("rankedEngine", ENGINE)
        if engine not in (ENGINE, RANKED_CASH_ENGINE, RANKED_ENGINE):
            raise ValueError("动量复验遇到未知撮合版本")
        if (
            record["at"] != stamp
            or record["previousAt"] != previous
            or stamp <= previous
            or previous_session(at.date() + timedelta(days=1)) != at.date()
        ):
            raise ValueError(f"{stamp} 账本时点衔接错误")
        yield (
            record,
            {
                "histories": histories,
                "end": at,
                "available": ready,
                "capital": spec["capital"],
                "universe": universe,
                "ranked_engine": engine,
            },
        )
        previous = stamp


def replay(spec, rows, previous, *, audit):
    """Independent cash-funded books. Never manufacture a tick for a missing decision."""
    rule = Rule.model_validate(spec["rule"])
    if rule.minimumHoldSessions != 2 or spec["capital"] <= 0 or len(set(spec["codes"])) != len(spec["codes"]):
        raise ValueError("需要有效的两交易日最短持有版本")
    original = rule.model_copy(update={"minimumHoldSessions": None})
    books = {arm: new_book(spec["capital"]) for arm in Arm}
    curves = {arm: [] for arm in Arm}
    sold = {}
    for record, clock in decision_frames(spec, rows, previous):
        stamp = record["at"]
        if previous[:10] != stamp[:10] or not sold:
            sold = {arm: set() for arm in Arm}
        scores = None
        for arm in Arm:
            current = _step(arm, books[arm], sold[arm], original, rule, clock, scores)
            if scores is None:
                # Scores are position-independent. Recompute once from the archived window.
                scores = current["scores"]
                if scores != record["scores"]:
                    raise ValueError(f"{stamp} 评分与原记录不一致")
            curves[arm].append(current)
        if audit:
            verify_hold(record, curves[Arm.HOLD][-1])
            control = curves[Arm.ORIGINAL][-1]
            if control["equity"] != record["control"] or control["events"] != record["controlEvents"]:
                raise ValueError(f"{stamp} 同步原规则回放与原账不一致")
        previous = stamp
    return curves


def metrics(points, prior, capital):
    opening = prior["equity"] if prior else capital
    pnl = money(points[-1]["equity"] - opening)
    peak, drawdown = opening, 0.0
    sold, repurchases = set(), set()
    fills = []
    for point in points:
        peak = max(peak, point["equity"])
        drawdown = max(drawdown, 1 - point["equity"] / peak)
        for event in point["events"]:
            if event["action"] != "成交":
                continue
            fills.append(
                {
                    "at": point["at"],
                    "code": event["code"],
                    "side": event["side"],
                    "price": event["price"],
                    "quantity": event["quantity"],
                    "fee": event["fee"],
                    "early": event.get("reason") == EARLY,
                }
            )
            key = (point["at"][:10], event["code"])
            if event["side"] == "SELL":
                sold.add(key)
            elif key in sold:
                repurchases.add(key)
    fees = money(sum(f["fee"] for f in fills))
    parts = forward_attribution.summarize(points, prior, capital, pnl, fees)
    if parts["residual"] != 0 or parts["receivableChange"] != 0:
        raise ValueError("动量复验损益尚未核平，暂停逐股归因")
    return {
        "opening": opening,
        "closing": points[-1]["equity"],
        "net": pnl / opening,
        "pnl": pnl,
        "beforeFees": parts["beforeFees"],
        "fees": fees,
        "drawdown": drawdown,
        "fills": len(fills),
        "earlySells": sum(event["early"] for event in fills),
        "repurchases": len(repurchases),
        "trades": fills,
        "openingMarks": prior["positionValues"] if prior else {},
        "closingMarks": points[-1]["positionValues"],
        "stocks": {r["code"]: r["net"] for r in parts["stocks"]},
    }


def _period(curves, capital, days, start, end):
    base = curves[Arm.HOLD]
    ticks = base[start + 1 : end + 1]
    counts = Counter(p["at"][:10] for p in ticks)
    observed = {p["at"][:16] for p in ticks}
    arms = {
        arm: metrics(points[start + 1 : end + 1], points[start] if start >= 0 else None, capital)
        for arm, points in curves.items()
    }
    return {
        "after": base[start]["at"][:10] if start >= 0 else None,
        "first": days[0],
        "end": days[-1],
        "observed": len(ticks),
        "expected": len(days) * len(CLOCKS),
        "missingCloses": [day for day in days if day + "T15:00" not in observed],
        "missingDays": [day for day in days if not counts[day]],
        "partial": sum(bool(p["stale"]) for p in ticks),
        "benchmark": base[end]["benchmark"] / (base[start]["benchmark"] if start >= 0 else capital) - 1,
        "arms": arms,
    }


def summarize(curves, capital, first):
    """Full and rolling windows share the same path. No liquidation or restart between windows."""
    points = curves[Arm.HOLD]
    if not points or points[-1]["at"][11:16] != "15:00" or points[0]["at"][:10] < first:
        raise ValueError("等待动量复验的完整收盘端点")
    days = sessions(first, points[-1]["at"][:10])
    closes = {
        point["at"][:10]: i
        for i, point in enumerate(points)
        if point["at"][11:16] == "15:00"
        and not any(set(path[i]["holdings"]).intersection(point["stale"]) for path in curves.values())
    }
    if days[-1] not in closes:
        raise ValueError("动量复验期末持仓缺少当时估值")
    periods = [_period(curves, capital, days, -1, len(points) - 1)]
    for i in range(len(days) - 1, WINDOW - 1, -1):
        start, end = closes.get(days[i - WINDOW]), closes.get(days[i])
        if start is not None and end is not None:
            periods.append(_period(curves, capital, days[i - WINDOW + 1 : i + 1], start, end))
    return periods
