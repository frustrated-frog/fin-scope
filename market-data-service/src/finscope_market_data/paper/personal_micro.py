"""Private replay and paired forward simulation. Keep the closing decision fixed until the first opening match."""
from datetime import date

from ..forecast.trading_calendar import next_session
from . import cross_lot_retention
from .engine import COMMISSION_RATE, MIN_COMMISSION, money, sellable_shares
from .personal_costs import MICRO_RATE
from .personal_profile import PersonalRuntime

RULE = "PERSONAL_MICRO_V1"


def runtime_for(runtime, profile, rule, trial):
    if not trial:
        return PersonalRuntime(runtime, profile)
    if (trial["rule"] != RULE or trial["threshold"] != MICRO_RATE or trial["image"] != rule["image"]
            or trial["control"] != rule.get("crossControl", False)
            or trial["control"] != rule.get("crossParentControl", False)):
        raise ValueError("前向成本实验与冻结规则不符")
    return PersonalRuntime(runtime, profile) if trial["control"] else CostRuntime(runtime, profile)


class CostRuntime(PersonalRuntime):
    """Only this sandbox can opt in. A user strategy cannot set this execution policy."""

    @staticmethod
    def freeze(policy, weights, held, day, plan=None):
        if plan and plan.openingPolicy:
            raise ValueError("原策略已使用开盘规则，无法叠加小额调仓对照")
        positions = {code: dict(shares=p["shares"], weight=p["weight"], target=weights[code])
                     for code, p in held.items() if code in weights and not p["stale"]}
        if positions:
            exposure = plan.exposure if plan else sum(weights.values())
            policy["personalCost"] = dict(rule=RULE, day=day, exposure=exposure, positions=positions)


def apply(book, weights, held, targets, openings, day):
    policy = book["crossAllocation"]
    frozen = policy["personalCost"]
    if frozen["rule"] != RULE or next_session(date.fromisoformat(frozen["day"])) != day.date():
        raise ValueError("小额调仓规则或交易日与冻结记录不符")
    # Never fund a retained position with another skipped purchase or an unconfirmed sale.
    budget = None
    if (held.keys() | weights.keys()) <= openings.keys():
        budget = cross_lot_retention.resources(book, held, targets, openings)
    audit = []
    for code, entry in sorted(frozen["positions"].items()):
        before, after = held.get(code, 0), targets.get(code, 0)
        if min(before, after) <= 0 or before == after or code not in openings:
            continue
        opening = openings[code]
        amount = money(abs(after - before) * opening)
        side = "ADD" if after > before else "TRIM"
        reason = None
        if entry["target"] != weights.get(code) or entry["shares"] != before:
            reason = "持股或冻结目标发生变化"
        elif amount * COMMISSION_RATE >= MIN_COMMISSION or amount * MICRO_RATE > MIN_COMMISSION:
            reason = "未达到小额调仓门槛"
        elif budget is None:
            reason = "组合开盘报价不全"
        elif side == "TRIM":
            available = sellable_shares(book["positions"][code], str(day.date()))
            reason = cross_lot_retention.blocked(policy, frozen, code, entry, before, after, opening, available, budget)
        if not reason:
            targets[code] = before
        audit.append(dict(day=str(day.date()), code=code, side=side, before=before, planned=abs(after - before),
                          opening=opening, amount=amount, retained=not reason,
                          reason=reason or ("略过小额加仓" if side == "ADD" else "略过被动减仓")))
    return audit
