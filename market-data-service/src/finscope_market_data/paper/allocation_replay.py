"""Join a decision to recorded execution by plan time, including fills on a later session."""
import json
from datetime import datetime

from .classic_recipe import expires_at
from .engine import INTERVAL, money


def attach(db, version, points, recipe):
    decisions = {p["at"]: p for p in points if p.get("selection", {}).get("ai", {}).get("evidence", {}).get("alternatives")}
    if not decisions:
        return
    for point in decisions.values():
        point["allocationReplay"] = {"ai": {}, "rule": {}, "through":point["at"]}
    end = expires_at(datetime.fromisoformat(max(decisions)), recipe.rebalance) + INTERVAL
    rows = db.execute("""SELECT at, json_extract(point,'$.events'), json_extract(point,'$.ruleEvents'),
        json_extract(point,'$.rebalance'), json_extract(point,'$.previousPlan')
        FROM paper_point WHERE id=? AND at>=? AND at<=? ORDER BY at""", (version, min(decisions), end.isoformat()))
    for at, events, rule_events, current, previous in rows:
        for source, encoded in (("ai",events),("rule",rule_events)):
            for event in json.loads(encoded or "[]"):
                plan_at = event.get("planAt")
                if plan_at not in decisions:
                    continue
                replay = decisions[plan_at]["allocationReplay"]
                replay["through"] = at
                stock = replay[source].setdefault(event["code"], {})
                stock.update(lastAt=at, outcome=event["action"], reason=event["reason"])
                if event["action"] == "成交":
                    qty = event["quantity"] if event["side"] == "BUY" else -event["quantity"]
                    stock["filled"] = stock.get("filled", 0) + qty
                    stock["fee"] = money(stock.get("fee", 0) + event["fee"])
        for encoded in (previous, current):
            plan = json.loads(encoded or "{}")
            if plan.get("at") not in decisions:
                continue
            replay = decisions[plan["at"]]["allocationReplay"]
            replay.update(through=at, status=plan["status"])
            for code, leg in plan["legs"].items():
                stock = replay["ai"].setdefault(code, {})
                stock.update(target=leg["target"], reason=leg.get("riskReason") or leg.get("lastOutcome") or leg.get("reason"))
                if leg.get("riskReason"):
                    stock["riskReason"] = leg["riskReason"]
