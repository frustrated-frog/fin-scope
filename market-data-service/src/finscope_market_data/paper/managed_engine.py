"""Daily portfolio construction and five-minute execution shared by both operating modes."""

from collections import defaultdict
from datetime import datetime
from math import floor

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..forecast.trading_calendar import next_session
from ..overnight.engine import expected_times
from . import portfolio_evaluation as ev
from .actions import apply_entitlements
from .desk_replay import StudyQuery, fill
from .order_execution import Algorithm, equity, scheduled_quantity, shares, volume_profile
from .engine import INTERVAL, money, new_book, sellable_shares
from . import portfolio_factor_model as factors
from .managed_decision import decide

CLOCKS = expected_times("15:00")


class PortfolioSpec(BaseModel):
    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, str_strip_whitespace=True
    )
    name: str = Field(min_length=1, max_length=64)
    policy: StudyQuery
    execution: Algorithm = "Immediate"
    slots: int = Field(default=6, ge=1, le=48)
    continuous: bool = False
    riskAversion: float = Field(default=1, ge=0, le=20)
    noTradeBand: float = Field(default=0.005, ge=0, le=0.1)
    tradePenaltyBps: float = Field(default=15, ge=0, le=500)

    @model_validator(mode="after")
    def validate_policy(self):
        if self.policy.mode != "portfolio" or self.policy.version == self.policy.second:
            raise ValueError("组合须选择不同的策略版本")
        if self.policy.date or self.policy.compareDate:
            raise ValueError("组合账户按交易日滚动，不能锁定情景日期")
        return self

    def budgets(self):
        p = self.policy
        if p.second is None:
            return {str(p.version): 1.0}
        return {str(p.version): p.split / 100, str(p.second): (100 - p.split) / 100}


def initial(spec):
    return dict(
        book=new_book(spec.policy.capital),
        marks={},
        signals={},
        orders=[],
        owners={},
        sourceFees=dict.fromkeys(spec.budgets(), 0.0),
        last=None,
        previous={},
        previousAt=None,
        targets={},
        planAt=None,
        reason="等待收盘配置",
        latestFills=[],
    )


def distribute(quantity, proportions):
    """Largest remainders conserve integer shares and cents, with stable ties."""
    available = {k: x for k, x in proportions.items() if x > 0}
    total = sum(available.values())
    if not total:
        return {}
    exact = {k: quantity * v / total for k, v in available.items()}
    result = {k: floor(v) for k, v in exact.items()}
    for k in sorted(exact, key=lambda k: (result[k] - exact[k], k))[
        : quantity - sum(result.values())
    ]:
        result[k] += 1
    return result


def reconcile_ownership(owners, desired):
    """Cross offsetting sleeve requirements inside the account without exchanging shares."""
    changes = {
        v: desired.get(v, 0) - owners.get(v, 0) for v in owners.keys() | desired.keys()
    }
    sellers = {v: -q for v, q in changes.items() if q < 0}
    buyers = {v: q for v, q in changes.items() if q > 0}
    matched = min(sum(sellers.values()), sum(buyers.values()))
    if matched:
        for v, n in distribute(matched, sellers).items():
            owners[v] -= n
        for v, n in distribute(matched, buyers).items():
            owners[v] = owners.get(v, 0) + n
    return matched


def record_fill(state, order, event, at):
    c = order["code"]
    owners = state["owners"].setdefault(c, {})
    buying = order["side"] == "BUY"
    desired = order.get("sourceTargets")
    if desired is None:
        demand = order["budgets"] if buying else owners
    else:
        sign = 1 if buying else -1
        demand = {
            v: sign * (desired.get(v, 0) - owners.get(v, 0))
            for v in desired.keys() | owners.keys()
        }
    portions = distribute(event["quantity"], demand)
    fees = distribute(round(100 * event["fee"]), portions)
    for version, quantity in portions.items():
        owners[version] = owners.get(version, 0) + (quantity if buying else -quantity)
        state["sourceFees"][version] = (
            money(state["sourceFees"][version] + fees[version] / 100)
            if quantity
            else state["sourceFees"][version]
        )
    order["done"] += event["quantity"]
    return dict(
        at=at,
        code=c,
        side=order["side"],
        price=event["price"],
        quantity=event["quantity"],
        fee=event["fee"],
        planAt=order.get("planAt"),
        sources={
            k: dict(quantity=n, fee=fees.get(k, 0) / 100)
            for k, n in portions.items()
            if n
        },
    )


def make_plan(state, spec, at, pool, closes, actions, volumes, path, member_pools):
    q, book = spec.policy, state["book"]
    day = at[:10]
    state["risk"] = None
    raw, contributions = defaultdict(float), defaultdict(dict)
    for version, budget in spec.budgets().items():
        if version not in state["signals"]:
            return "等待成员策略产生首个有效目标"
        for c, w in state["signals"][version].items():
            if c in member_pools[version] and w > 0:
                contributions[c][version] = w * budget
                raw[c] += w * budget
    codes = set(raw) | set(book["positions"])
    nav = equity(book, state["marks"])
    sectors = ev.sectors_as_of(path, day, codes | pool)
    cov, tilt, model = factors.fit(codes, pool, sectors, closes, actions, day, q)
    trade_day = next_session(datetime.fromisoformat(at).date())
    rows = {
        c: dict(
            price=state["marks"].get(c, 0),
            shares=shares(book, c),
            sellable=sellable_shares(
                book["positions"].get(c, {}), str(trade_day) if trade_day else day
            ),
            stale=c not in closes[day],
            dailyVolume=ev.liquidity(volumes, c, day),
        )
        for c in codes
    }
    context = dict(
        day=day,
        equity=nav,
        cash=book["cash"],
        raw=dict(raw),
        rows=rows,
        sectors={c: sectors[c] for c in codes},
        covariance=cov,
        tilt={c: tilt[c] for c in codes if c in tilt},
        model=model,
    )
    state["decisionInput"] = context
    decision = decide(context, spec)
    state["risk"] = decision["risk"]
    state["targets"] = decision["targets"]
    if decision["blocked"]:
        return decision["blocked"]
    for c, row in sorted(state["targets"].items()):
        owners = state["owners"].setdefault(c, {})
        desired = distribute(row["shares"], contributions[c] or owners)
        state["targets"][c]["internalShares"] = (
            reconcile_ownership(owners, desired)
            if q.fraction and not rows[c]["stale"]
            else 0
        )
        delta = row["shares"] - rows[c]["shares"]
        if delta:
            profile, samples = (volume_profile(volumes.get(c, {}), CLOCKS, day, 0, spec.slots)
                                if spec.execution == "VWAP" else (None, 0))
            state["orders"].append(
                dict(
                    code=c,
                    side="BUY" if delta > 0 else "SELL",
                    quantity=abs(delta),
                    done=0,
                    sourceTargets=desired,
                    volumeProfile=profile,
                    profileDays=samples,
                    planAt=at,
                )
            )
    if state["orders"]:
        state["lastOrders"] = []
    state["planAt"] = at
    return decision["reason"]


def advance(state, spec, at, bars, *, close_inputs=None):
    """Match existing parents first. New close targets become eligible next session."""
    if state["last"] and at <= state["last"]:
        return []
    book, day, clock = state["book"], at[:10], at[11:16]
    end = datetime.fromisoformat(at)
    for c, b in bars.items():
        if b.actions:
            before = shares(book, c)
            apply_entitlements(book, c, b.actions)
            change = shares(book, c) - before
            owners = state["owners"].get(c, {})
            for k, v in distribute(change, owners).items():
                owners[k] += v
            state["orders"] = [o for o in state["orders"] if o["code"] != c]
        state["marks"][c] = b.close
        book["anchors"].setdefault(c, b.close)
    index = CLOCKS.index(clock) + 1
    fills = []
    for order in sorted(state["orders"], key=lambda o: (o["side"] == "BUY", o["code"])):
        if not ev.adjacent(order["planAt"][:10], day) or index > spec.slots:
            continue
        c = order["code"]
        prior = (
            state["previous"].get(c)
            if state["previousAt"]
            in ((end - INTERVAL).isoformat(), state["planAt"] if index == 1 else None)
            else None
        )
        sent = scheduled_quantity(
            spec.execution,
            order["quantity"],
            order["done"],
            200 if c.startswith(("688", "689")) else 100,
            index,
            spec.slots,
            prior,
            spec.policy.participation,
            order.get("volumeProfile"),
        )
        event = fill(
            book,
            c,
            order["side"],
            sent,
            bars.get(c),
            end,
            spec.policy,
            None,
            prior_volume=prior,
        )
        if event:
            fills.append(record_fill(state, order, event, at))
    if state["orders"]:
        previous_orders = {o["code"]: o for o in state.get("lastOrders", [])}
        updates = [
            dict(
                o,
                status=(
                    "已成交"
                    if o["done"] == o["quantity"]
                    else "已到期"
                    if index >= spec.slots or not ev.adjacent(o["planAt"][:10], day)
                    else "部分成交"
                    if o["done"]
                    else "待成交"
                ),
            )
            for o in state["orders"]
        ]
        previous_orders.update({o["code"]: o for o in updates})
        state["lastOrders"] = list(previous_orders.values())
    state["orders"] = [
        o
        for o in state["orders"]
        if o["done"] < o["quantity"]
        and index < spec.slots
        and ev.adjacent(o["planAt"][:10], day)
    ]
    state["previous"] = {c: b.volume for c, b in bars.items() if not b.estimated}
    state["previousAt"] = state["last"] = at
    if clock == "15:00":
        state["targets"] = {}
        state["risk"] = None
        state["planAt"] = at
        state["reason"] = (
            make_plan(state, spec, at, **close_inputs)
            if close_inputs
            else "缺少同步收盘输入"
        )
    book["equity"] = equity(book, state["marks"])
    state["latestFills"] = (state["latestFills"] + fills)[-24:]
    return fills
