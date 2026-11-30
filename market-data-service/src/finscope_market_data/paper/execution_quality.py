"""Archive approved board-lot instructions and evaluate their implementation shortfall."""
import json
from collections import defaultdict
from datetime import datetime

from .allocation_options import quote_cost
from .engine import money
from .classic_recipe import expires_at


def observed_close(histories, code, stamp):
    for bar in reversed(histories.get(code, ())):
        observed = bar.observed_at.isoformat()
        if observed == stamp and bar.volume and not getattr(bar, "estimated_volume", False):
            return bar.close
        if observed < stamp:
            break
    return None


def capture(book, point, histories, source, *, approved_at=None):
    """Match old fills first, close superseded instructions, then freeze new post-risk targets."""
    at = point["at"]
    active = book.setdefault("executionIntents", {})
    plan = book.get("rebalancePlan") or {}
    events = []

    def emit(intent, kind, **facts):
        events.append(dict(source=source, planAt=intent["planAt"], start=intent["start"],
                           code=intent["code"], kind=kind, **facts))

    for fill in point["events"]:
        code = fill["code"]
        intent = active.get(code)
        if (intent and fill["action"] == "成交" and fill.get("planAt") == intent["planAt"]
                and fill["side"] == intent["side"]):
            intent["remaining"] -= fill["quantity"]
            emit(intent, "FILL", fill={k:fill.get(k) for k in
                 ("side","quantity","price","executionOpen","commission","stampTax","fee","available")})

    for code, intent in list(active.items()):
        leg = plan.get("legs", {}).get(code, {})
        end = min(at, intent["until"])
        ex_day = book.get("actionWindows", {}).get(code, {}).get("exDate", "")
        ex_action = intent["start"][:10] < ex_day <= end[:10]
        reason = None
        if intent["remaining"] == 0:
            reason = "全部成交"
        elif ex_action:
            reason = "除权导致价格口径变化"
        elif at >= intent["until"]:
            reason = "到达预定截止时点"
        elif plan.get("at") != intent["planAt"]:
            reason = "后续计划替换"
        elif leg.get("target") != intent["target"]:
            reason = leg.get("riskReason") or leg.get("allocationReason") or "目标股数调整"
        elif plan.get("status") != "进行中":
            reason = plan.get("reason") or plan.get("status") or "计划结束"
        if reason:
            emit(intent, "CLOSE", end=end, price=None if ex_action else observed_close(histories, code, end),
                 reason=reason, comparable=not ex_action)
            del active[code]
        else:
            emit(intent, "PENDING", reason=leg.get("lastOutcome") or leg.get("reason"))

    if plan.get("status") == "进行中":
        for code, leg in plan["legs"].items():
            held = point["holdings"].get(code, 0)
            delta = leg["target"] - held
            if not delta or code in active:
                continue
            # Earlier points may predate the protocol. Start only at an observed approval or revision.
            revised = any(e["code"] == code and e["kind"] == "CLOSE" for e in events)
            if plan["at"] != at and not revised and leg.get("qualityRiskAt") != at:
                continue
            expiry = plan["expires"]
            if delta > 0 and leg.get("signalExpiry"):
                expiry = min(expiry, leg["signalExpiry"])
            if at >= expiry:
                continue
            price = observed_close(histories, code, at)
            side = "BUY" if delta > 0 else "SELL"
            intent = dict(planAt=plan["at"], start=at, code=code, side=side, target=leg["target"],
                          remaining=abs(delta), until=expiry)
            active[code] = intent
            fees = [money(x) for x in quote_cost(delta, price)] if price is not None else None
            emit(intent, "OPEN", before=held, target=leg["target"], side=side, quantity=abs(delta), price=price,
                 approvedAt=approved_at, until=expiry, estimate=money(sum(fees)) if fees else None,
                 estimateTerms=dict(zip(("commission","tax","slippage"),fees)) if fees else None,
                 reason=leg.get("riskReason") or leg.get("allocationReason") or point.get("selection", {}).get("optionReason"))
    return events


def stop(book, at):
    """Close outstanding instructions without inventing a trade or a price at an administrative time."""
    events = []
    for source, ledger in (("ai", book), ("rule", book.get("ruleShadow") or {})):
        for intent in ledger.pop("executionIntents", {}).values():
            events.append(dict(source=source, kind="CLOSE", code=intent["code"], planAt=intent["planAt"],
                               start=intent["start"], end=min(at, intent["until"]), price=None,
                               comparable=True, reason="账户已停止，剩余调仓取消"))
    if events:
        book["executionStop"] = dict(at=at, events=events)


def summarize(opening, fills, close, through, reason):
    side = 1 if opening["side"] == "BUY" else -1
    approved = opening["quantity"]
    qty = sum(f["quantity"] for f in fills)
    remaining = approved - qty
    reference = opening["price"]
    volume = sum(f["quantity"] * f["price"] for f in fills)
    measured = all(f["executionOpen"] is not None for f in fills)
    delay = money(sum(side * f["quantity"] * (f["executionOpen"] - reference) for f in fills)) if measured and reference is not None else None
    slippage = money(sum(side * f["quantity"] * (f["price"] - f["executionOpen"]) for f in fills)) if measured else None
    commission = money(sum(f["commission"] for f in fills)) if all(f["commission"] is not None for f in fills) else None
    tax = money(sum(f["stampTax"] for f in fills)) if all(f["stampTax"] is not None for f in fills) else None
    terminal = close and close["price"]
    opportunity = 0. if remaining == 0 else None
    if remaining > 0 and reference is not None and terminal is not None and close["comparable"]:
        opportunity = money(side * remaining * (terminal - reference))
    components = dict(delay=delay, slippage=slippage, commission=commission, tax=tax, opportunity=opportunity)
    complete = close and close["comparable"] and remaining >= 0 and all(v is not None for v in components.values())
    total = money(sum(components.values())) if complete else None
    driver = max(components, key=lambda k:abs(components[k])) if total is not None and any(components.values()) else None
    return dict(opening=opening, fills=fills, close=close, through=through, reason=reason,
                filled=qty, remaining=remaining, averagePrice=round(volume/qty, 4) if qty else None,
                completion=qty/approved, components=components, total=total, largest=driver,
                friction=money(slippage+commission+tax) if None not in (slippage,commission,tax) else None)


def key(event):
    return (event["planAt"], event["start"], event["code"])


def reports(stream, wanted, cutoff=None):
    records = defaultdict(dict)
    for at, events in stream:
        if cutoff and at > cutoff:
            break
        for event in events:
            identity = key(event)
            if identity not in wanted:
                continue
            group = records[identity].setdefault(event["source"], dict(fills=[], close=None))
            group["through"] = at
            kind = event["kind"]
            if kind == "OPEN":
                group["opening"] = event
            elif kind == "FILL":
                group["fills"].append(dict(at=at, **event["fill"]))
            elif kind == "CLOSE":
                group["close"] = event
            if event.get("reason"):
                group["reason"] = event["reason"]
    output = []
    for (plan, start, code), sources in sorted(records.items(), reverse=True):
        row = dict(planAt=plan, start=start, code=code, id=f"{plan}/{start}/{code}")
        for source, state in sources.items():
            if "opening" in state:
                row[source] = summarize(state["opening"], state["fills"], state["close"], state["through"], state.get("reason"))
        if "ai" in row or "rule" in row:
            output.append(row)
    return output


def report(db, version, points, recipe, *, at_close=False, stopped=None):
    wanted = {key(event) for p in points for event in p.get("executionQualityEvents", ())}
    if not wanted:
        return dict(cases=[], lesson=None, recorded=any("executionQualityEvents" in p for p in points))
    # Include the first observed tick after the scheduled end, even after a long gap.
    cutoff = points[-1]["at"]
    until = cutoff if at_close else expires_at(datetime.fromisoformat(cutoff), recipe.rebalance).isoformat()
    first = min(identity[1] for identity in wanted)
    rows = db.execute("""SELECT at,json_extract(point,'$.executionQualityEvents') FROM paper_point
        WHERE id=? AND at>=? AND at<=COALESCE((SELECT min(at) FROM paper_point WHERE id=? AND at>=?),?)
        ORDER BY at""", (version, first, version, until, until))
    stream = [(at, json.loads(raw)) for at,raw in rows if raw]
    day_cases = reports(stream, wanted, cutoff)
    # Teach the largest absolute settled discrepancy known by the selected close.
    candidates = [(row, source, row[source]) for row in day_cases for source in ("ai","rule") if source in row]
    lesson = None
    if candidates:
        row, source, result = max(candidates, key=lambda v:(v[2]["total"] is not None, abs(v[2]["total"] or 0),
                                                           v[2]["filled"], v[1]=="ai"))
        lesson = dict(caseId=row["id"], code=row["code"], source=source, asOf=cutoff, start=row["start"],
                      approval=result["opening"], end=result["close"], fills=result["fills"],
                      components=result["components"], total=result["total"], largest=result["largest"], reason=result["reason"],
                      filled=result["filled"], remaining=result["remaining"])
    if stopped and not at_close:
        stream.append((stopped["at"], stopped["events"]))
    return dict(cases=day_cases if at_close else reports(stream, wanted), lesson=lesson, recorded=True)
