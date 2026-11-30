"""Reduce actual fills, dated signals and final board-lot plans into a cross-session journal."""
from enum import StrEnum


class Stage(StrEnum):
    OBSERVE = "OBSERVE"
    READY = "READY"
    ENTER = "ENTER"
    HOLD = "HOLD"
    ADJUST = "ADJUST"
    EXIT = "EXIT"
    REVIEW = "REVIEW"
    EXPIRED = "EXPIRED"


def record(book, point):
    states = book.setdefault("investmentState", {})
    at = point["at"]
    records = []
    selection = point.get("selection", {})
    signals = selection.get("signals", {}) or point.get("dailyAlpha", {}).get("signals", {})
    ai = selection.get("ai", {})
    reasons = {v["code"]: v["reason"] for v in ai.get("items", [])}
    plan = book.get("rebalancePlan") or {}
    legs = plan.get("legs", {}) if plan.get("status") == "进行中" else {}
    actual = point["holdings"]

    def emit(code, stage, reason, *, signal=None, fill=None):
        state = states.setdefault(code, dict(since=at))
        prior = state.get("stage")
        if prior in (Stage.EXPIRED, Stage.REVIEW) and signal:
            state["since"] = at
        if signal:
            previous_group = (state.get("signal") or {}).get("group", signal["group"]) if "group" in signal else None
            status = "WATCH" if signal.get("expectedExcess") is None else "ACTIVE"
            if previous_group is not None and signal["group"] < previous_group:
                status = "WEAKENED"
            state["signal"] = dict(signal, status=status)
        elif state.get("signal") and state["signal"].get("expires") and state["signal"]["expires"] <= at:
            state["signal"] = dict(state["signal"], status="EXPIRED")
        state.update(stage=stage, reason=reason, at=at, shares=actual.get(code, 0))
        row = dict(**state, code=code, previous=prior)
        if fill:
            row.update(quantity=fill["quantity"], price=fill["price"], fee=fill["fee"])
        records.append(row)

    filled = set()
    for fill in point["events"]:
        if fill["action"] != "成交":
            continue
        c = fill["code"]
        filled.add(c)
        qty = actual.get(c, 0)
        stage = Stage.EXIT if not qty else Stage.ENTER if fill["side"] == "BUY" and qty == fill["quantity"] else Stage.ADJUST
        emit(c, stage, fill.get("signalReason") or fill["reason"], fill=fill)
        if not qty:
            emit(c, Stage.REVIEW, f"已清仓，本次卖出 {fill['quantity']} 股，成交费用 {fill['fee']:.2f} 元")

    for c in sorted(set(signals) | set(legs) | set(states)):
        last = states.get(c, {})
        qty = actual.get(c, 0)
        leg = legs.get(c, {})
        signal = signals.get(c)
        if not signal and not last and not qty:
            continue
        if not signal and not qty and not leg.get("remaining") and last.get("stage") in (Stage.REVIEW, Stage.EXPIRED):
            continue
        old_expiry = last.get("signal", {}).get("expires")
        if not signal and old_expiry and old_expiry <= at and not qty and not leg.get("remaining"):
            emit(c, Stage.EXPIRED, "观察期限已到，本次机会结束")
            continue
        if c in filled and not signal:
            continue
        if qty and leg.get("remaining") and (leg.get("riskReason") or not selection.get("skipped")):
            stage, reason = Stage.ADJUST, leg.get("riskReason") or reasons.get(c) or leg.get("reason")
        elif qty:
            stage, reason = Stage.HOLD, reasons.get(c) or ai.get("reason") or "持仓仍在账户内"
        elif leg.get("remaining", 0) > 0 and not selection.get("skipped"):
            stage, reason = Stage.READY, reasons.get(c) or leg.get("reason")
        elif signal or last.get("stage") == Stage.READY:
            stage = Stage.OBSERVE
            reason = ((ai.get("comparison") or {}).get("reason") if c in selection.get("targets", {}) else None)
            reason = reason or reasons.get(c) or ai.get("reason") or "已记录因子信号，等待入场条件"
        else:
            continue
        if signal or stage != last.get("stage") or (old_expiry and old_expiry <= at and last.get("signal", {}).get("status") != "EXPIRED") or (leg.get("riskReason") and reason != last.get("reason")):
            emit(c, stage, reason, signal=signal)
    return records
