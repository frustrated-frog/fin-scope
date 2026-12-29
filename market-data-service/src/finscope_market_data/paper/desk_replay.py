"""Research-only capital and execution replays on frozen decisions and five-minute bars."""

from collections import defaultdict
from datetime import datetime, timedelta
from functools import lru_cache
from math import ceil
from statistics import median
from types import SimpleNamespace
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..overnight.engine import expected_times
from ..forecast.trading_calendar import consecutive_observed_sessions
from . import walk_forward
from .actions import apply_entitlements
from .engine import INTERVAL, MIN_COMMISSION, money, new_book
from .order_execution import equity, match_child, scheduled_quantity, shares, volume_profile
from .investment_budget import target_shares
from .personal_profile import Profile


IndustryCaps = Annotated[
    dict[Annotated[str, Field(min_length=1, max_length=80)], Annotated[float, Field(ge=0, le=1)]],
    Field(max_length=100),
]


class PersonalCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    operation: Literal["SAVE", "ADAPT", "INDEPENDENT", "ASTRA", "LOTS", "COST", "START_COST", "BLEND", "RETRY"]
    revision: int = Field(ge=1)
    settings: Profile | None = None


class StudyQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    mode: Literal["capacity", "execution", "master", "market", "allocation", "style", "portfolio", "capitalPreview",
                  "personalResearch", "personalTrial", "alphaResearch", "alphaTrial", "alphaRegimes", "alphaMix", "alphaDecay",
                  "alphaMixCheck", "alphaMixCohort", "alphaSelection", "alphaRegistry", "alphaPair", "opportunityDesk",
                  "eventPopulation", "accountRanking", "accountControl", "accountMonitor", "momentumTrial",
                  "momentumSelection", "momentumExecution", "minuteSources", "minuteExecution", "longHorizon",
                  "longHorizonIncome", "longHorizonEarnings", "longHorizonFactors"]
    accountIds: list[Annotated[int, Field(gt=0)]] = Field(default_factory=list, max_length=200)
    personal: PersonalCommand | None = None
    researchJob: int | None = Field(default=None, gt=0)
    trialPhase: Literal["development", "holdout"] = "holdout"
    trialSource: Literal["minute", "daily", "forward"] = "minute"
    researchFamily: str | None = Field(default=None, min_length=1, max_length=80)
    partnerFamily: str | None = Field(default=None, min_length=1, max_length=80)
    cohortWindow: Literal["registered", "prior"] = "registered"
    page: int = Field(default=1,ge=1,le=100000)
    economic: bool = False
    eventKind: str | None = Field(default=None,max_length=32)
    query: str | None = Field(default=None,max_length=64)
    account: str | None = Field(default=None,max_length=64)
    action: Literal["RUNNING","PAUSED","STOPPED","SUCCESSOR","SWITCH"] | None = None
    version: int = Field(gt=0)
    second: int | None = Field(default=None, gt=0)
    capital: float = Field(default=10000, ge=1000, le=100_000_000)
    split: int = Field(default=50, ge=1, le=99)
    participation: float = Field(default=0.05, gt=0, le=0.2)
    impactBps: float = Field(default=10, ge=0, le=200)
    slots: int = Field(default=6, ge=1, le=48)
    aversion: float = Field(default=3, ge=0, le=20)
    costs: float = Field(default=1, ge=0.25, le=4)
    parent: int = Field(default=0, ge=0)
    method: Literal["STRATEGY", "EQUAL", "RISK_PARITY", "MIN_VARIANCE"] = "STRATEGY"
    benchmark: Literal["POOL", "FIRST"] = "POOL"
    fraction: Literal[0, 0.5, 1] = 1
    stockCap: float = Field(default=0.35, gt=0, le=1)
    industryCap: float = Field(default=0.55, gt=0, le=1)
    riskCap: float = Field(default=0.35, gt=0, le=2)
    momentumCap: float = Field(default=1, gt=0, le=5)
    industryCaps: IndustryCaps = Field(default_factory=dict)
    riskModel: Literal["SHRINK_V1", "FACTOR_V1", "SAMPLE", "EWMA", "LEDOIT_WOLF", "STYLE6_V1"] = "SHRINK_V1"
    riskDays: int = Field(default=10, ge=5, le=60)
    compareDate: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    checkThrough: str | None = Field(default=None, pattern=r"^\d{2}:\d{2}$")
    horizonSection: Literal["overview", "quality", "earlier", "archive"] | None = None


    def industry_limit(self, sector):
        return min(self.industryCap, self.industryCaps.get(sector, self.industryCap))


@lru_cache(maxsize=4)
def bars_for(jobs, digests, start, end):
    frames = defaultdict(dict)
    for digest in digests:
        data = jobs.snapshot_payload(digest)
        for code, rows in data["bars"].items():
            for at, op, hi, lo, cl, vol, amount, est, *extra in rows:
                if at < data["eligibleFrom"] or not start <= at[:10] <= end:
                    continue
                frames[at][code] = SimpleNamespace(
                    open=op,
                    high=hi,
                    low=lo,
                    close=cl,
                    volume=vol,
                    amount=amount,
                    estimated=est,
                    actions=extra[1] if len(extra) > 1 else [],
                )
    return dict(sorted(frames.items()))


def load(lab, version):
    with lab.db() as db:
        spec, h, _ = walk_forward.source(db, version)
    frames = bars_for(
        lab.jobs, tuple(h["classicSnapshots"]), h["firstDay"], h["lastDay"]
    )
    if not frames or not h.get("decisions"):
        raise ValueError("此版本没有可回放的五分钟行情或决策")
    return dict(
        version=version,
        name=spec["rule"]["name"],
        history=h,
        frames=frames,
        recipe=spec["rule"]["recipe"],
        feeLimit=spec["rule"]["recipe"]["maxFeeBps"],
        codes=spec["codes"],
    )


def fill(book, code, side, amount, bar, end, query, available, fee_limit=0, prior_volume=0):
    event = match_child(book, code, side, amount, bar, end, query, available, fee_limit, prior_volume)
    return event if event["action"] == "成交" else None


def risk_exits(history):
    """Date risk overrides independently of the original target. Old final snapshots
    are usable only from the last revision unless the exit has its own timestamp."""
    changes = defaultdict(dict)
    for plan in history.get("plans", []):
        for c, leg in plan["legs"].items():
            if not leg.get("riskReason"):
                continue
            at = leg.get("riskAt") or leg.get("qualityRiskAt")
            if not at and plan.get("source") == "盘中风控":
                at = plan["at"]
            if not at:
                # Older ledgers kept only the last revision. Its final timestamp is
                # the earliest time we can safely consume the final override.
                at = plan.get("updated")
            if at:
                changes[at][c] = plan["at"]
    return changes


def replay(sources, budgets, query, *, book_at=None, sleeves_at=None):
    # Each sleeve owns its actual lots and cash. All sleeves consume the same per-bar liquidity.
    sleeves = []
    for source, budget in zip(sources, budgets):
        h = source["history"]
        plans = {p["at"]: p for p in h.get("plans", [])}
        decisions = {
            d["at"]: d["targets"] for d in h["decisions"] if not d.get("skipped")
        }
        sleeves.append(
            dict(
                book=new_book(budget),
                source=source,
                plans=plans,
                decisions=decisions,
                riskExits=risk_exits(h),
                selectedAt="",
                pending={},
                weights={},
                start=budget,
                slip=0.0,
                requested=defaultdict(int),
                filled=defaultdict(int),
                below_lot=defaultdict(int),
                minimum_fees=0,
            )
        )
    common = sorted(set.intersection(*(set(s["frames"]) for s in sources)))
    if not common or any(not any(t in s["decisions"] for t in common) for s in sleeves):
        raise ValueError("所选策略缺少共同回放时段或共同区间内的目标")
    marks, previous, curve, volumes = (
        {},
        {},
        [],
        defaultdict(lambda: defaultdict(float)),
    )
    for at in common:
        end = datetime.fromisoformat(at)
        bars = {}
        for source in sources:
            for c, bar in source["frames"][at].items():
                if c in bars and vars(bars[c]) != vars(bar):
                    raise ValueError("相同证券的冻结行情不一致，无法合账")
                bars[c] = bar
        left = {c: int(b.volume * query.participation) for c, b in bars.items()}
        for sleeve in sleeves:
            book, pending = sleeve["book"], sleeve["pending"]
            for c, b in bars.items():
                apply_entitlements(book, c, b.actions)
            for c, order in sorted(
                pending.items(), key=lambda item: (item[1]["side"] == "BUY", item[0])
            ):
                if (
                    end - INTERVAL < order["available"]
                    or at > order["expires"]
                    or not order["remain"]
                    or c not in bars
                ):
                    continue
                event = fill(
                    book,
                    c,
                    order["side"],
                    order["remain"],
                    bars[c],
                    end,
                    query,
                    left[c],
                    sleeve["source"]["feeLimit"],
                    previous.get(c),
                )
                if event:
                    q = event["quantity"]
                    if money(event["fee"] - event.get("stampTax", 0)) == MIN_COMMISSION:
                        sleeve["minimum_fees"] += 1
                    left[c] -= q
                    order["remain"] -= q
                    sleeve["filled"][c] += q
                    sign = 1 if order["side"] == "BUY" else -1
                    sleeve["slip"] += sign * q * (event["price"] - bars[c].open)
            for c, b in bars.items():
                marks[c] = b.close
                book["anchors"].setdefault(c, b.close)
            latest = at if at in sleeve["decisions"] else sleeve["selectedAt"]
            exits = {c for c, origin in sleeve["riskExits"].get(at, {}).items() if origin >= latest}
            if at in sleeve["plans"] or at in sleeve["decisions"] or exits:
                plan = sleeve["plans"].get(at, {})
                weights = sleeve["decisions"].get(at)
                if weights is None:
                    weights = {c: leg["weight"] for c, leg in plan.get("legs", {}).items()}
                    affected = set(weights)
                    sleeve["weights"].update(weights)
                else:
                    affected = set(weights) | set(book["positions"])
                    pending.clear()
                    sleeve["selectedAt"] = at
                    sleeve["weights"] = dict(weights)
                if exits:
                    weights = {**weights, **dict.fromkeys(exits, 0.)}
                    affected.update(exits)
                    sleeve["weights"].update(dict.fromkeys(exits, 0.))
                nav = equity(book, marks)
                for c in affected:
                    pending.pop(c, None)
                    if c not in marks:
                        continue
                    target = target_shares(c, weights.get(c, 0.0), nav, marks[c])
                    if not target and weights.get(c, 0) > 0:
                        sleeve["below_lot"][c] += 1
                    diff = target - shares(book, c)
                    if diff > 0:
                        lot = 200 if c.startswith(("688", "689")) else 100
                        diff = diff // lot * lot
                    if diff:
                        sleeve["requested"][c] += abs(diff)
                        pending[c] = dict(
                            side="BUY" if diff > 0 else "SELL",
                            remain=abs(diff),
                            available=end + timedelta(seconds=3),
                            expires=plan.get("expires", at[:10] + "T15:00:00+08:00"),
                        )
        if at == sleeves_at:
            return sleeves, marks
        if at == book_at:
            book = sleeves[0]["book"]
            book.update(equity=equity(book, marks), marks=marks)
            return book
        for c, b in bars.items():
            if not b.estimated:
                previous[c] = b.volume
                volumes[c][at[:10]] += b.volume
        if at[11:16] == "15:00" or at == common[-1]:
            curve.append(
                dict(
                    day=at[:10],
                    equity=money(sum(equity(s["book"], marks) for s in sleeves)),
                )
            )
    capital = sum(budgets)
    total = curve[-1]["equity"]
    details, holdings = [], []
    for s in sleeves:
        b = s["book"]
        details.append(
            dict(
                version=s["source"]["version"],
                budget=s["start"],
                cash=b["cash"],
                equity=equity(b, marks),
                fees=b["fees"],
                fills=b["fills"],
                receivable=b.get("dividendReceivable", 0),
            )
        )
        for c in set(s["requested"]) | set(b["positions"]) | set(s["below_lot"]):
            qty = shares(b, c)
            daily = list(volumes[c].values())[-20:]
            holdings.append(
                dict(
                    version=s["source"]["version"],
                    code=c,
                    shares=qty,
                    value=money(qty * marks[c]),
                    requested=s["requested"][c],
                    filled=s["filled"][c],
                    belowLot=s["below_lot"][c],
                    exitDays=ceil(qty / (median(daily) * query.participation))
                    if qty and daily and median(daily) > 0
                    else (None if qty else 0),
                )
            )
    fees = money(sum(d["fees"] for d in details))
    slip = money(sum(s["slip"] for s in sleeves))
    requested, filled = (sum(h[k] for h in holdings) for k in ("requested", "filled"))
    return dict(
        capital=capital,
        net=total / capital - 1,
        gross=(total + fees + slip) / capital - 1,
        fees=fees,
        slippage=slip,
        completion=filled / requested if requested else None,
        minimumFees=sum(s["minimum_fees"] for s in sleeves),
        equity=total,
        sleeves=details,
        holdings=sorted(
            holdings,
            key=lambda h: (h["filled"] - h["requested"], -h["value"], h["code"]),
        ),
        curve=curve,
    )


def execution(source, query):
    frames = source["frames"]
    parents = []
    seen = set()
    for order in source["history"]["trades"]:
        code, at = order.get("code"), order["at"]
        key = (order.get("planAt"), code, order.get("side"))
        if order.get("action") != "信号" or not order.get("maxShares") or key in seen:
            continue
        bar = frames.get(at, {}).get(code)
        if bar:
            seen.add(key)
            parents.append(
                dict(
                    at=at,
                    available=order["available"],
                    code=code,
                    side=order["side"],
                    quantity=order["maxShares"],
                    price=bar.close,
                )
            )
    if query.parent >= len(parents):
        raise ValueError("没有对应的历史指令，请选择其他时点")
    p = parents[query.parent]
    code, at, quantity = p["code"], p["at"], p["quantity"]
    lot = 200 if code.startswith(("688", "689")) else 100
    available = datetime.fromisoformat(p["available"])
    schedule = [
        available.replace(
            hour=int(clock[:2]), minute=int(clock[3:]), second=0, microsecond=0
        )
        for clock in expected_times("15:00")
    ]
    ticks = [end.isoformat() for end in schedule if end - INTERVAL >= available][
        : query.slots
    ]
    previous_slot = {
        b.isoformat(): a.isoformat() for a, b in zip(schedule, schedule[1:])
    }
    clocks = [t.strftime("%H:%M") for t in schedule]
    sessions = defaultdict(dict)
    for when, quotes in frames.items():
        prior = quotes.get(code)
        if when[:10] < at[:10] and when[11:16] in clocks and prior and not prior.estimated and prior.volume is not None:
            sessions[when[:10]][when[11:16]] = prior.volume
    daily = {day: [slots[t] for t in clocks] for day, slots in sessions.items() if len(slots) == len(clocks)}
    profile, sample_days = (volume_profile(daily, clocks, at[:10], clocks.index(ticks[0][11:16]), len(ticks))
                            if ticks else (None, 0))
    cases = []
    for method in ("Immediate", "TWAP", "VWAP", "POV"):
        book, done, path = new_book(query.capital), 0, []
        if p["side"] == "SELL":
            book["positions"][code] = dict(
                lots=[["0001-01-01", quantity]], cost=money(quantity * p["price"])
            )
        notional = 0.0
        for index, t in enumerate(ticks, 1):
            bar = frames.get(t, {}).get(code)
            prior = frames.get(previous_slot.get(t, at), {}).get(code)
            sent = scheduled_quantity(method, quantity, done, lot, index, len(ticks),
                                      prior.volume if prior and not prior.estimated else None,
                                      query.participation, profile)
            target = done + sent
            event = fill(
                book,
                code,
                p["side"],
                sent,
                bar,
                datetime.fromisoformat(t),
                query,
                None,
                source["feeLimit"],
                prior.volume if prior and not prior.estimated else 0,
            )
            if event:
                done += event["quantity"]
                notional += event["quantity"] * event["price"]
            qty = event["quantity"] if event else 0
            path.append(
                dict(
                    at=t,
                    target=min(quantity, target),
                    done=done,
                    sent=sent,
                    filled=qty,
                    participation=qty / bar.volume
                    if bar and not bar.estimated and bar.volume
                    else None,
                )
            )
        mark = frames.get(ticks[-1], {}).get(code) if ticks else None
        last = mark.close if mark else p["price"]
        cases.append(
            dict(
                method=method,
                profileDays=sample_days if method == "VWAP" else None,
                path=path,
                done=done,
                fees=book["fees"],
                fills=book["fills"],
                shortfall=money(
                    (1 if p["side"] == "BUY" else -1)
                    * (
                        notional
                        - done * p["price"]
                        + (quantity - done) * (last - p["price"])
                    )
                    + book["fees"]
                )
                if ticks and (mark or done == quantity)
                else None,
                completion=done / quantity if quantity else None,
            )
        )
    return dict(parents=parents, target=quantity, cases=cases, parent=query.parent)


def market(source, query):
    frames = source["frames"]
    days = sorted({t[:10] for t in frames})
    day = query.date or days[-1]
    if day not in days:
        raise ValueError("所选日期不在冻结行情中")
    last = max(t for t in frames if t[:10] == day)
    pools = [p for p in source["history"]["universeTimeline"] if p["at"] <= last]
    if not pools:
        raise ValueError("该日缺少已登记的股票池")
    pool = max(pools, key=lambda p: p["at"])
    history = {c: {} for c in pool["codes"]}
    for t, bars in frames.items():
        if t > last:
            break
        for c in history.keys() & bars.keys():
            b = bars[c]
            r = history[c].setdefault(
                t[:10],
                dict(close=None, volume=0, measured=True, actions=False, through=t),
            )
            r.update(
                close=b.close,
                volume=r["volume"] + b.volume,
                measured=r["measured"] and not b.estimated,
                actions=r["actions"] or bool(b.actions),
                through=t,
            )
    rows = []
    prev = days[days.index(day) - 1] if days.index(day) > 0 else None
    for c, h in history.items():
        cur, before = h.get(day), h.get(prev)
        ret = (
            cur["close"] / before["close"] - 1
            if cur
            and before
            and consecutive_observed_sessions(
                datetime.fromisoformat(prev).date(), datetime.fromisoformat(day).date()
            )
            and not cur["actions"]
            and cur["through"][11:16] == before["through"][11:16] == "15:00"
            else None
        )
        rows.append(
            dict(
                code=c,
                close=cur["close"] if cur else None,
                change=ret,
                volume=cur["volume"] if cur and cur["measured"] else None,
            )
        )
    return dict(
        days=days,
        day=day,
        knownAt=pool["at"],
        rows=sorted(rows, key=lambda r: (r["change"] is None, -(r["change"] or 0))),
    )


def analyze(lab, query):
    src = load(lab, query.version)
    codes = set(src["codes"])
    meta = dict(
        version=query.version,
        first=src["history"]["firstDay"],
        last=src["history"]["lastDay"],
    )
    if query.mode == "portfolio":
        from .portfolio_plan import analyze as plan

        sources = [src]
        if query.second is not None:
            if query.second == query.version:
                raise ValueError("请选择不同的策略版本")
            sources.append(load(lab, query.second))
        result = plan(sources, query, lab.path, getattr(lab, "index_store", None))
        codes.update(result["pool"])
        codes.update(r["code"] for r in result["stocks"])
        meta.update(first=result["dates"][0], last=result["day"])
    elif query.mode == "execution":
        result = execution(src, query)
    elif query.mode == "style":
        from .desk_style_risk import analyze as style_risk

        result = style_risk(src)
    elif query.mode == "allocation":
        from .desk_allocation import evaluate

        result = evaluate(src, query, replay)
    elif query.mode == "market":
        result = market(src, query)
        codes.update(r["code"] for r in result["rows"])
        if query.compareDate:
            compare = market(src, query.model_copy(update={"date": query.compareDate}))
            result["comparison"] = dict(day=compare["day"], rows=compare["rows"])
            codes.update(r["code"] for r in compare["rows"])
    elif query.mode == "capacity":
        levels = sorted(
            {
                min(100_000_000, query.capital * f)
                for f in (1, 10, 100, 1000, 10000)
                if query.capital * f >= 1000
            }
        )
        result = dict(levels=[replay([src], [level], query) for level in levels])
    else:
        if not query.second or query.second == query.version:
            raise ValueError("请选择两套不同的策略")
        other = load(lab, query.second)
        codes.update(other["codes"])
        first = money(query.capital * query.split / 100)
        result = replay([src, other], [first, money(query.capital - first)], query)
        meta.update(first=result["curve"][0]["day"], last=result["curve"][-1]["day"])
    return dict(
        **meta,
        mode=query.mode,
        codes=sorted(codes),
        result=result,
        stockNames=lab.name_lookup(codes) if lab.name_lookup else {},
    )
