"""Daily portfolio construction and five-minute execution shared by both operating modes."""

from collections import defaultdict
from datetime import datetime
from math import floor
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..forecast.trading_calendar import next_session
from ..overnight.engine import expected_times
from . import portfolio_evaluation as ev
from .actions import apply_entitlements
from .desk_replay import StudyQuery
from .order_execution import Algorithm, equity, match_child, scheduled_quantity, shares, volume_profile
from .engine import INTERVAL, money, new_book, sellable_shares
from . import strategy_ledger as sleeves, strategy_capital, investment_mandate
from . import portfolio_factor_model as factors
from .managed_decision import check_purchase, decide

CLOCKS = expected_times("15:00")


class PortfolioSpec(BaseModel):
    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, str_strip_whitespace=True
    )
    name: str = Field(min_length=1, max_length=64)
    historyMode: Literal["FROZEN", "RULES"] = "FROZEN"
    policy: StudyQuery
    execution: Algorithm = "Immediate"
    slots: int = Field(default=6, ge=1, le=48)
    investment: investment_mandate.InvestmentMandate | None = None
    capitalPolicy: strategy_capital.CapitalMandate | None = None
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
        if self.capitalPolicy:
            keys = set(self.budgets())
            if str(self.policy.version) not in keys or (self.policy.second and str(self.policy.second) not in keys):
                raise ValueError("策略预算必须包含选定的策略成员")
            if (self.capitalPolicy.capacities.keys() | self.capitalPolicy.riskBudgets.keys()) - keys:
                raise ValueError("容量和风险预算只能指定组合成员")
        return self

    def budgets(self):
        if self.capitalPolicy and self.capitalPolicy.members:
            return self.capitalPolicy.members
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


def fill_portions(state, order, quantity):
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
    return distribute(quantity, demand)


def record_fill(state, order, event, at):
    c = order["code"]
    buying = order["side"] == "BUY"
    owners = state["owners"].setdefault(c, {})
    portions = fill_portions(state, order, event["quantity"])
    fees = distribute(round(100 * event["fee"]), portions)
    gross = sleeves.split_amount(event["quantity"] * event["price"], portions)
    for version, quantity in portions.items():
        if "sleeves" in state:
            sleeves.trade(state, version, c, owners.get(version, 0), quantity if buying else -quantity,
                          gross.get(version, 0), fees.get(version, 0)/100)
            anchor = order.get("referencePrice", event["price"])
            row = state["sleeves"][version]
            row["execution"] = money(row["execution"] + quantity * (anchor-event["price"]) * (1 if buying else -1))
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


def queue_exits(state, at):
    """Latch each member's liquidation until its shares are gone, including across sessions."""
    pending = state.setdefault("pendingExits", {})
    for key, codes in state.get("memberExits", {}).items():
        for c in codes:
            pending.setdefault(c, {})[key] = "历史风险退出"
    for key, memory in state.get("memberMemory", {}).items():
        for c, reason in (memory.get("intent") or {}).get("riskExits", {}).items():
            pending.setdefault(c, {})[key] = reason
    for code, exits in list(pending.items()):
        owners = state["owners"].get(code, {})
        exits = {k: reason for k, reason in exits.items() if owners.get(k)}
        if not exits:
            del pending[code]
            continue
        pending[code] = exits
        quantity = sum(owners[k] for k in exits)
        desired = {k: n for k,n in owners.items() if k not in exits}
        previous = next((o for o in state["orders"] if o["code"] == code), None)
        if previous:
            if previous.get("riskExit") and previous["sourceTargets"] == desired and previous["quantity"]-previous["done"] == quantity:
                continue
            previous.update(status="已撤销", reason="独立风险退出优先", updated=at)
            state["orders"] = [o for o in state["orders"] if o is not previous]
        state["orders"].append(dict(
            code=code, side="SELL", planAt=at, referencePrice=state["marks"][code],
            sourceTargets=desired, sources={k:dict(at=at,weight=0,reason=r) for k,r in exits.items()},
            reasons=["独立风险退出", *sorted(set(exits.values()))],
            targetWeight=sum(desired.values())*state["marks"][code]/equity(state["book"],state["marks"]),
            riskExit=True, method="Immediate", quantity=quantity, quantityAtApproval=quantity,
            done=0, status="待成交", children=[]))


def make_plan(state, spec, at, pool, closes, actions, volumes, path, member_pools, store=None):
    queue_exits(state, at)
    q, book = spec.policy, state["book"]
    day = at[:10]
    state["risk"] = None
    if spec.capitalPolicy and set(spec.budgets()) <= state["signals"].keys():
        strategy_capital.close_allocation(state, spec, at, volumes)
    raw, contributions = defaultdict(float), defaultdict(dict)
    for version in spec.budgets():
        budget = state.get("capitalWeights", spec.budgets())[version]
        if version not in state["signals"]:
            return "等待成员策略产生首个有效目标"
        for c, w in state["signals"][version].items():
            if c in member_pools[version] and w > 0 and budget > 0:
                contributions[c][version] = w * budget
                raw[c] += w * budget
    codes = set(raw) | set(book["positions"])
    nav = equity(book, state["marks"])
    sectors = ev.sectors_as_of(path, day, codes | pool)
    cov, tilt, model = factors.fit(codes, pool, sectors, closes, actions, day, q, path, store)
    strategy_capital.look_through(state, cov, nav)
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
    if "sleeves" in state:
        context["memberLimits"] = {
            k: dict(limit=limit/nav, fractions={c: contributions[c].get(k, 0.)/raw[c] for c in raw})
            for k, limit in sleeves.limits(state, nav).items()
        }
    if spec.investment:
        keys = sorted(raw)
        context["forecast"] = investment_mandate.forecast_at(spec.investment, keys, [raw[k] for k in keys],
            cov, day, q.riskDays, closes, actions, path, store)
    state["decisionInput"] = context
    decision = decide(context, spec)
    state["risk"] = decision["risk"]
    state["targets"] = decision["targets"]
    if decision["blocked"]:
        return decision["blocked"]
    reduce_risk = any(state["owners"].get(code,{}).get(key,0) > 0 for key in spec.budgets()
                      for code in (state.get("memberExits",{}).get(key,[]) or
                                   (state.get("memberMemory",{}).get(key,{}).get("intent") or {}).get("riskExits",{})))
    if (spec.investment and spec.investment.stockCycle == "WEEKLY" and state.get("lastStockPlan")
            and not strategy_capital.due(day,"WEEKLY") and not reduce_risk and not decision["risk"].get("actualBreaches")):
        state["targets"] = {}
        return "沿用持仓，等待周度股票配置"
    state["lastStockPlan"] = day
    state["orderRisk"] = {key: context[key] for key in ("covariance", "tilt", "sectors")}
    for c, row in sorted(state["targets"].items()):
        owners = state["owners"].setdefault(c, {})
        if c in state.get("pendingExits", {}):
            row["reasons"].append("独立风险退出优先，暂停普通调仓")
            continue
        desired = distribute(row["shares"], contributions[c] or owners)
        before = dict(owners)
        state["targets"][c]["internalShares"] = (
            reconcile_ownership(owners, desired)
            if q.fraction and not rows[c]["stale"]
            else 0
        )
        if state["targets"][c]["internalShares"] and "sleeves" in state:
            acquired = {k: n-before.get(k, 0) for k, n in owners.items() if n > before.get(k, 0)}
            state["owners"][c] = before
            blocked = sleeves.approve_purchase(state, state["marks"], nav, rows[c]["price"], 0, acquired, internal=True)
            if blocked:
                row.update(internalShares=0, shares=rows[c]["shares"], sizedWeight=row["currentWeight"], estimate=0)
                row["reasons"].append(blocked)
                continue
            state["owners"][c] = owners
            sleeves.cross(state, c, before, rows[c]["price"], at)
        delta = row["shares"] - rows[c]["shares"]
        if delta:
            profile, samples = (volume_profile(volumes.get(c, {}), CLOCKS, day, 0, spec.slots)
                                if spec.execution == "VWAP" else (None, 0))
            state["orders"].append(
                dict(
                    code=c,
                    referencePrice=rows[c]["price"],
                    targetWeight=row["weight"],
                    reasons=row["reasons"],
                    sources={v: dict(weight=contributions[c].get(v, 0),
                                     at=state.get("signalTimes", {}).get(v),
                                     reason=state.get("memberMemory", {}).get(v, {}).get("intent", {}).get("reason"))
                             for v in spec.budgets() if contributions[c].get(v) or owners.get(v)},
                    method=spec.execution,
                    status="待成交",
                    quantityAtApproval=abs(delta),
                    children=[],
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


def withdrawn_buy(state, order, opening):
    if order["side"] == "BUY":
        for version, source in order.get("sources", {}).items():
            intent = state.get("memberMemory", {}).get(version, {}).get("intent")
            if not intent or not source.get("weight"):
                continue
            code = order["code"]
            expiry = min(intent["expires"], intent.get("expiries", {}).get(code, intent["expires"]))
            if opening >= expiry:
                return "成员信号已到期"
            if not (intent.get("targets") or {}).get(code):
                return intent.get("riskExits", {}).get(code) or "成员已撤回买入目标"
    return None


def advance(state, spec, at, bars, *, close_inputs=None):
    """Match existing parents first. New close targets become eligible next session."""
    if state["last"] and at <= state["last"]:
        return []
    book, day, clock = state["book"], at[:10], at[11:16]
    budgets = spec.budgets()
    if spec.capitalPolicy:
        budgets = {k: w*(1-spec.capitalPolicy.reserve) for k,w in budgets.items()} | {"reserve":spec.capitalPolicy.reserve}
    sleeves.open_ledger(state, budgets)
    if not state["ledgerStart"]:
        state["ledgerStart"] = at
    if day != (state.get("last") or "")[:10]:
        state["capitalEvents"] = []
    end = datetime.fromisoformat(at)
    opening_marks = {**state["marks"], **{c: b.open for c, b in bars.items()}}
    for c, b in bars.items():
        if b.actions:
            before = shares(book, c)
            claims = book.get("dividendReceivable", 0)
            apply_entitlements(book, c, b.actions)
            increase = money(book.get("dividendReceivable", 0) - claims)
            for k, amount in sleeves.split_amount(increase, state["owners"].get(c, {})).items():
                r = state["sleeves"][k]
                r["receivable"] = money(r["receivable"] + amount)
                r["realized"] = money(r["realized"] + amount)
            change = shares(book, c) - before
            owners = state["owners"].get(c, {})
            for k, v in distribute(change, owners).items():
                owners[k] += v
            for order in state["orders"]:
                if order["code"] == c:
                    order.update(status="已撤销", reason="公司行为改变股数或参考价", updated=at)

        state["marks"][c] = b.close
        book["anchors"].setdefault(c, b.close)
    index = CLOCKS.index(clock) + 1
    fills = []
    for order in sorted(state["orders"], key=lambda o: (o["side"] == "BUY", o["code"])):
        if order.get("status") == "已撤销":
            continue
        if not order.get("riskExit") and (not ev.adjacent(order["planAt"][:10], day) or index > spec.slots):
            order.update(status="已到期", reason="已过执行窗口", updated=at)
            continue
        c = order["code"]
        withdrawn = withdrawn_buy(state, order, (end - INTERVAL).isoformat())
        if withdrawn:
            order.update(status="已撤销", reason=withdrawn, updated=at)
            continue
        prior = state["previous"].get(c) if state["previousAt"] in (
            (end - INTERVAL).isoformat(), order["planAt"] if index == 1 else None
        ) else None
        sent = scheduled_quantity(
            order.get("method", spec.execution), order["quantity"], order["done"],
            200 if c.startswith(("688", "689")) else 100, index, spec.slots,
            prior, spec.policy.participation, order.get("volumeProfile"),
        )
        if order.get("notBefore") and end - INTERVAL < datetime.fromisoformat(order["notBefore"]):
            if index == spec.slots:
                order.update(status="已到期", reason="改量后已无可执行时段", updated=at)
            continue

        def approve(quantity, price, fee):
            blocked = check_purchase(book, opening_marks, c, quantity, price, fee, state.get("orderRisk"), spec.policy)
            if blocked:
                return blocked
            portions = fill_portions(state, order, quantity)
            return sleeves.approve_purchase(state, opening_marks, equity(book, opening_marks), price, fee, portions)

        event = match_child(book, c, order["side"], sent, bars.get(c), end, spec.policy, None, prior_volume=prior,
                            approve=approve if order["side"] == "BUY" else None)
        child = dict(at=at, sent=sent, filled=event.get("quantity", 0), price=event.get("price"),
                     fee=event.get("fee", 0), reason=event.get("reason") or "按本时段行情成交",
                     action=event["action"])
        if event["action"] == "成交":
            fills.append(record_fill(state, order, event, at))
            if child["filled"] < sent:
                child["action"] = "部分成交"
                child["reason"] = event.get("riskLimit") or "可成交数量受时段成交量、可用资金或可卖数量限制"
        child["remaining"] = order["quantity"] - order["done"]
        order.setdefault("children", []).append(child)
        if order["done"] == order["quantity"]:
            status = "已成交"
        elif index == spec.slots and not order.get("riskExit"):
            status = "已到期"
        else:
            status = "部分成交" if order["done"] else "待成交"
        order.update(status=status, reason=child["reason"], updated=at)
    if state["orders"]:
        previous_orders = {o["code"]: o for o in state.get("lastOrders", [])}
        previous_orders.update({o["code"]: o for o in state["orders"]})
        state["lastOrders"] = list(previous_orders.values())
    state["orders"] = [o for o in state["orders"] if o["status"] in ("待成交", "部分成交")]
    state["previous"] = {c: b.volume for c, b in bars.items() if not b.estimated}
    state["previousAt"] = state["last"] = at
    queue_exits(state, at)
    if clock == "15:00":
        state["targets"] = {}
        state["risk"] = None
        state["planAt"] = at
        state["reason"] = (
            make_plan(state, spec, at, **close_inputs)
            if close_inputs
            else "缺少同步收盘输入"
        )
    if fills:
        if state.get("pendingCapital"):
            sleeves.settle_budgets(state, at)
    book["equity"] = equity(book, state["marks"])
    state["latestFills"] = (state["latestFills"] + fills)[-24:]
    return fills
