"""Prospective daily books settle only plans frozen before the live opening."""
import asyncio
from datetime import datetime, time, timedelta
import json
import logging
import sqlite3
from types import SimpleNamespace

from ..forecast.trading_calendar import next_session, previous_session
from ..providers.baostock_suspensions import BaostockSuspensionProvider
from ..providers.base import ProviderError
from ..research_panel import stock_key
from . import alpha_forward_prices, cross_allocation, cross_lot_retention, cross_targets, forward_attribution, research_rights
from . import cross_contracts, cross_flows, cross_migration, cross_rights, personal_micro, personal_rights
from . import performance_ledger
from .alpha_daily import get
from .cross_experiment_archive import digest as experiment_digest
from .cross_universe import DatedSelection, UniverseScreen
from .cross_focus import marginal_budget
from .cross_timing import environment
from .cross_panel import CrossPanel, period
from .cross_signals import ClockedPanel, ResearchPanel
from .engine import MIN_COMMISSION, SHANGHAI, advance, money, one_lot_cost, position_details, unfilled_reason, valid_bar
from .opening_feed import attach_quote_audit, opening_window, ready_to_match
from .personal_profile import PersonalRuntime, Profile
from .python_runtime import PythonStrategy

log = logging.getLogger(__name__)

DATED_INPUTS = {"inflow": "FLOW_V1", "migration": "MIGRATION_V1", "contracts": "CONTRACTS_V1"}
FLOW_WINDOWS = {"FLOW_V1": 3, "MIGRATION_V1": 6}


def now():
    return datetime.now(SHANGHAI)


def accounts(paper):
    with paper.db() as db:
        return db.execute("""SELECT a.*,v.spec FROM paper_account a JOIN paper_version v USING(id)
            WHERE a.lifecycle='RUNNING' AND json_type(v.spec,'$.rule.crossCadence')='text'""").fetchall()


def save_observation(db, row, book, status, point):
    updated = db.execute("""UPDATE paper_account SET book=?,status=?,revision=revision+1
        WHERE id=? AND revision=? AND lifecycle='RUNNING'""",
                         (json.dumps(book, ensure_ascii=False, allow_nan=False), status, row["id"], row["revision"]))
    if updated.rowcount and point:
        db.execute("INSERT INTO paper_point VALUES(?,?,?)",
                   (row["id"], point["at"], json.dumps(point, ensure_ascii=False, allow_nan=False)))
    return bool(updated.rowcount)


def write(paper, row, book, status, point=None):
    with paper.db() as db:
        return save_observation(db, row, book, status, point)


def write_matched(paper, waiting, row, book, status, point):
    """A partial quote batch or a stale row must not advance just one experimental account."""
    trial = book.get("costTrial")
    if not trial:
        return write(paper, row, book, status, point)
    job = trial["job"]
    observation = (row, book, status, point)
    if job not in waiting:
        waiting[job] = observation
        return False
    other = waiting.pop(job)
    if (other[1]["costTrial"] != dict(trial, control=not trial["control"])
            or other[1]["personalProfile"] != book["personalProfile"]
            or (other[3] or {}).get("at") != (point or {}).get("at")
            or other[1].get("crossPeriod") != book.get("crossPeriod")):
        raise ValueError("前向成本配对、收盘日或决策日不一致")
    with paper.db() as db:
        db.execute("BEGIN IMMEDIATE")
        if not all(save_observation(db, *item) for item in (other, observation)):
            db.rollback()
            return False
    return True


def ticket(book, day, target, published):
    book["crossPlan"] = dict(day=str(target), asOf=day, frozen=published.isoformat())
    opening = datetime.combine(target, time(9, 30), SHANGHAI).isoformat()
    for order in book["pending"]:
        order.update(available=opening, frozenAt=published.isoformat())


def plan_valid(book, stamp):
    plan = book.get("crossPlan", {})
    day = str(stamp.date())
    return (plan.get("day") == day and (bool(book["pending"]) or plan.get("targetExecution") and not plan.get("consumed"))
            and plan.get("frozen", "9999") < day + "T09:30:00")


def requested_codes(book):
    plan = book["crossPlan"]
    if plan.get("targetExecution"):
        retry = plan.get("remaining")
        return retry.keys() if retry is not None else book["crossTargets"].keys() | book["positions"].keys()
    return {order["code"] for order in book["pending"]}


def quote_codes(book):
    # A retry restricts orders, but sizing a cost pair still needs independent portfolio marks.
    if book.get("costTrial"):
        return book["crossTargets"].keys() | book["positions"].keys()
    return requested_codes(book)


async def execute_open(paper, rows, stamp):
    plans = [(row, json.loads(row["book"])) for row in rows]
    plans = [(row, book) for row, book in plans if plan_valid(book, stamp)]
    codes = {code for _, book in plans for code in quote_codes(book)}
    if not codes:
        return
    bars, attempts = await paper.opening_feed.collect(codes, stamp, now)
    end = datetime.combine(stamp.date(), time(9, 35), SHANGHAI)
    bars = {c: bar for c, bar in bars.items()
            if valid_bar(bar) and bar.observed_at == end and not getattr(bar, "estimated_volume", False)}
    current = now()
    plans = [(row, book) for row, book in plans if ready_to_match(quote_codes(book), bars, stamp, current)]
    if not plans:
        return
    day = str(stamp.date())
    seconds = (end + timedelta(minutes=5) - current).total_seconds()
    try:
        async with asyncio.timeout(max(0., seconds - 1.)):
            await asyncio.gather(*(research_rights.refresh(paper, book, day, only_current=True) for _, book in plans))
    except TimeoutError:
        log.info("开盘权益待核验，下一次日终估值重试")
    if not opening_window(now()):
        return
    waiting = {}
    for row, book in plans:
        spec = json.loads(row["spec"])
        matcher = match_weight_open if book["crossPlan"].get("targetExecution") else match_open
        point = matcher(book, bars, end, current, spec["capital"])
        attach_quote_audit(point["events"], bars, attempts)
        write_matched(paper, waiting, row, book, "开盘撮合完成，等待有效收盘", point)


def match_open(book, bars, end, published, capital):
    requested = {order["code"] for order in book["pending"]}
    relevant = requested | book["positions"].keys() if "crossTargets" in book else requested
    data = {code: [bars[code]] for code in relevant & bars.keys()}
    point = advance(book, None, data, end, published, capital, decide=lambda *_: ({}, {}))
    point.update(benchmark=book.get("crossBenchmark", capital), reason="冻结日频计划的开盘撮合")
    point["stale"] = sorted(book["positions"].keys() - data.keys())
    book["stale"] = point["stale"]
    forward_attribution.record_marks(book, point)
    if "crossTargets" in book:
        book["crossRealized"] = target_deviation(book)
        point["targetDeviation"] = book["crossRealized"]
    return point


def freeze_weights(book, weights, day, target, published, *, remaining=None, retry_attempt=False):
    book["crossTargets"] = weights
    book["pending"] = []
    book["crossPlan"] = dict(day=str(target), asOf=day, frozen=published.isoformat(), targetExecution=True,
                             remaining=remaining, retryAttempt=retry_attempt, targets=len(weights), belowLot=0, missingRaw=0)
    book["crossPlan"]["orders"] = len(requested_codes(book))


def match_targets(book, weights, bars, end, retry):
    if "personalProfile" in book:
        profile = Profile.model_validate(book["personalProfile"])
        profile.check(weights.keys() | book["positions"].keys())
        if any(w > profile.maxWeight + 1e-10 for w in weights.values()):
            raise ValueError("个人账户目标超出单股上限")
    personal_cost = (book.get("crossAllocation") or {}).get("personalCost")
    if book.get("crossPlan", {}).get("retryAttempt"):
        personal_cost = None
    return cross_targets.trade(
        book, weights, bars, end.replace(minute=30), quote=lambda bar: bar.open,
        capacity=lambda bar: (int(bar.volume * .05), "首根五分钟成交量的 5% 不足一个交易单位"),
        reject=lambda order, bar, _: unfilled_reason(order, bar, end), retry=retry,
        bounds=lambda bar: (bar.low, bar.high),
        opening_policy=personal_micro.apply if personal_cost else cross_lot_retention.apply,
    )


def match_weight_open(book, bars, end, published, capital):
    plan = book["crossPlan"]
    day = end.date().isoformat()
    plan["consumed"] = True
    prices = {c: bars[c] for c in bars.keys() & (book["crossTargets"].keys() | book["positions"].keys())}
    trades, remaining = match_targets(book, book["crossTargets"], prices, end, plan.get("remaining"))
    next_day = next_session(end.date())
    # A combined account needs fresh authorization from every member before the next opening.
    if remaining and not plan.get("members") and plan.get("remaining") is None and not plan.get("retryAttempt") and next_day:
        freeze_weights(book, book["crossTargets"], day, next_day, published, remaining=remaining, retry_attempt=True)
    book["stale"] = sorted(book["positions"].keys() - prices.keys())
    book["equity"] = money(book["cash"] + book.get("dividendReceivable", 0.) +
                           sum(p["price"] * sum(q for _, q in p["lots"]) for p in book["positions"].values()))
    book["last"] = end.isoformat()
    book["crossRealized"] = target_deviation(book)
    point = dict(at=end.isoformat(), equity=book["equity"], cash=book["cash"], stale=book["stale"],
                 events=trades, holdings={c: sum(q for _, q in p["lots"]) for c, p in book["positions"].items()},
                 benchmark=book.get("crossBenchmark", capital), scores={}, targetDeviation=book["crossRealized"],
                 reason="按开盘价格分配整手及跟踪未完成目标")
    if "personalProfile" in book:
        attempted = {e["code"] for e in trades}
        point["zeroLots"] = sorted(c for c in book["crossTargets"].keys() & prices.keys()
                                   if c not in book["positions"] and c not in attempted
                                   and c not in book.get("crossReduceOnly", ()) and not plan.get("retryAttempt"))
    if book.get("costTrial"):
        point["unpricedTargets"] = sorted(book["crossTargets"].keys() - prices.keys())
        point["trialDecision"] = plan["asOf"]
    if book.get("lotDecisions"):
        point["lotDecisions"] = book.pop("lotDecisions")
    forward_attribution.record_marks(book, point)
    return point


def target_deviation(book):
    targets = book["crossTargets"]
    equity = book["equity"]
    weights = {c: p["price"] * sum(q for _, q in p["lots"]) / equity
               for c, p in book["positions"].items()} if equity > 0 else {}
    target_exposure, exposure = sum(targets.values()), sum(weights.values())
    distance = sum(abs(weights.get(c, 0.) - targets.get(c, 0.)) for c in targets.keys() | weights.keys())
    return dict(targetCount=len(targets), heldCount=len(weights), targetHeld=len(targets.keys() & weights.keys()),
                targetExposure=target_exposure, actualExposure=exposure,
                deviation=(distance + abs(target_exposure - exposure)) / 2,
                stale=len(book.get("stale", [])))

def validation_additions(root, day):
    out = {}
    # Read supplementary, independently reconciled closes from the existing archive.
    for path in sorted((root / "alpha-forward-closes").glob("*.json"))[-65:]:
        if path.stem <= day:
            for code, bar in (get(path, {}).get("bars") or {}).items():
                key = stock_key(code)
                if key:
                    opening, _, _, close, volume, amount = bar
                    out.setdefault(key, {})[path.stem] = (opening, close, "QFQ", volume, amount)
    return out


def anchor_index(book, day, index):
    if book.get("crossIndexBase"):
        return
    if book.setdefault("crossIndexBaseDay", day) == day and index:
        book["crossIndexBase"] = index


def settle(book, raw, end, capital, index, source="DAILY_BARS"):
    if "crossTargets" in book:
        day = str(end.date())
        research_rights.capture(book, day)
        research_rights.apply(book, day)
    stale = []
    for code, position in book["positions"].items():
        if code in raw:
            position.update(price=raw[code].close, pricedAt=end.isoformat())
        else:
            stale.append(code)
    values = {c: p["price"] * sum(q for _, q in p["lots"]) for c, p in book["positions"].items()}
    book["equity"] = money(book["cash"] + book.get("dividendReceivable", 0.) + sum(values.values()))
    book["stale"] = stale
    anchor_index(book, str(end.date()), index)
    base = book.get("crossIndexBase")
    book["crossBenchmark"] = money(capital * index / base) if index and base else None
    book["crossMarkDay"] = str(end.date())
    book["last"] = end.isoformat()
    point = dict(at=end.isoformat(), equity=book["equity"], cash=book["cash"],
                benchmark=book["crossBenchmark"], benchmarkSource=source if book["crossBenchmark"] else "MISSING",
                scores={}, stale=stale, events=[],
                holdings={c: sum(q for _, q in p["lots"]) for c, p in book["positions"].items()},
                reason="官方未复权收盘估值", unresolvedActions=research_rights.unresolved(book))
    if "crossTargets" in book:
        book["crossRealized"] = target_deviation(book)
        point["targetDeviation"] = book["crossRealized"]
    return point


def portfolio_state(book, end):
    details = position_details(book, end)
    equity = book["equity"]
    for code, entry in details.items():
        price = book["positions"][code]["price"]
        value = money(entry["shares"] * price)
        entry.update(price=price, marketValue=value, weight=value / equity if equity else 0.,
                     stale=code in book.get("stale", ()))
    return dict(cash=book["cash"], equity=equity, dividendReceivable=book.get("dividendReceivable", 0.),
                positions={code: entry["shares"] for code, entry in details.items()}, positionDetails=details,
                previousTargets=dict(book.get("crossTargets", {})), fees=book["fees"], realized=book["realized"])


def decide_portfolio(book, rows, day, program, capital, end, control, raw, panel, *, market_close=None):
    prices = {c: raw[c].close for c in rows.keys() & raw.keys()}
    for code, row in rows.items():
        if row.get("minute_closes"):
            prices.setdefault(code, row["minute_closes"][-1])
    state = portfolio_state(book, end)
    held = state["positionDetails"]
    outside = held.keys() - rows.keys()
    for code in outside:
        if not held[code]["stale"] and book["positions"][code].get("pricedAt") == end.isoformat():
            prices[code] = held[code]["price"]
    state["rawCloses"] = prices
    decision = program.decide_cross_section(rows, day, capital=capital, control=control, portfolio=state)
    if decision is None:
        return None, None
    if isinstance(decision, cross_allocation.RankedTargets):
        # A stale holding may reserve a slot, but its last mark isn't a fresh close.
        sizing = {code: held[code]["price"] for code in outside} | prices
        weights, policy = cross_allocation.targets(decision, book, sizing, panel, day)
        if weights:
            for code in weights.keys() & outside:
                weights[code] = min(weights[code], held[code]["weight"])
            if decision.exposurePolicy:
                weights, policy["sizing"] = cross_allocation.size_exposure(
                    decision, weights, held, state["equity"], panel, day
                )
            if decision.bufferWeakAdditions:
                market = market_close or environment(panel, day, panel.rows(day))
                events = []
                weights, _ = marginal_budget(weights, book, {day: market}, day, events, carry=False)
                if events:
                    policy["marginalBudget"] = events[0]
            if isinstance(program, personal_micro.CostRuntime):
                program.freeze(policy, weights, held, day, decision)
            else:
                cross_lot_retention.freeze(decision, policy, weights, held, day)
        return weights, policy
    if decision and isinstance(program, PersonalRuntime):
        policy = {"method": "PERSONAL", "maxWeight": program.profile.maxWeight}
        if isinstance(program, personal_micro.CostRuntime):
            program.freeze(policy, decision, held, day)
        return decision, policy
    return decision, None


def activate_allocation(book, rows, weights, policy):
    if weights is None:
        return
    if policy and policy.get("method"):
        book["crossAllocation"] = policy
    else:
        book.pop("crossAllocation", None)
    book["crossReduceOnly"] = sorted(weights.keys() - rows.keys())


def record_trial_decision(book, rows, raw, day, program):
    trial = book.get("diagnosisTrial")
    if not trial or len(trial["days"]) >= trial["window"]:
        return
    plan = book["crossPlan"]
    observed = (getattr(program, "revision_checks", None) or {}).get(day)
    prices = {code: raw[code].close for code in rows.keys() & raw.keys()}
    record = {
        "target": plan["day"], "frozen": plan["frozen"],
        "frame": experiment_digest([list(rows), rows, prices]),
        "weights": experiment_digest(book["crossTargets"]),
        "codes": sorted(quote_codes(book)),
        "orders": plan["orders"],
    }
    if not trial["control"] and observed is not None:
        record["checks"] = {
            "checked": sum(v is not None for v in observed.values()),
            "hits": sum(v is True for v in observed.values()),
            "missing": sum(v is None for v in observed.values()),
        }
    previous = trial["days"].setdefault(day, record)
    if previous != record:
        raise ValueError("同一实验账户不允许改写已冻结的收盘决策")


def prepare_orders(book, rows, raw, day, target, program, capital, clock, end, *, capital_aware=False,
                   control=False, target_aware=False, portfolio_aware=False, panel=None):
    if portfolio_aware:
        weights, policy = decide_portfolio(book, rows, day, program, capital, end, control, raw, panel)
    else:
        options = {"capital": capital} if capital_aware else {}
        if control:
            options["control"] = True
        weights = program.decide_cross_section(rows, day, **options) if rows else {}
    published = clock()
    if published >= datetime.combine(target, time(9, 30), SHANGHAI):
        return False
    if weights is None:
        if book.get("costTrial"):
            # Explicit hold. An empty retry set keeps this leg paired without submitting a trade.
            book.pop("crossAllocation", None)
            freeze_weights(book, book.get("crossTargets", {}), day, target, published, remaining={})
        return True
    if portfolio_aware:
        activate_allocation(book, rows, weights, policy)
    if target_aware:
        freeze_weights(book, weights, day, target, published)
        record_trial_decision(book, rows, raw, day, program)
    else:
        plan_weights(book, raw, day, target, weights, capital, published, end, track=capital_aware)
    return True


def plan_weights(book, raw, day, target, weights, capital, published, end, *, track=False):
    # Explicit zero exits. An unpriced name keeps its existing state.
    desired = weights | {code: 0. for code in book["positions"] if code not in weights}
    marks = {code: [raw[code]] for code in desired.keys() & raw.keys()}
    permitted = {code: value for code, value in desired.items() if code in marks}
    scores = dict(permitted)
    if permitted:
        last, stale = book["last"], book.get("stale", [])
        advance(book, None, marks, end, end, capital, decide=lambda *_: (permitted, scores),
                check_sellable=False)
        book.update(last=last, stale=stale)
    ticket(book, day, target, published)
    book["crossPlan"].update(
        orders=len(book["pending"]), targets=len(weights), missingRaw=len(weights.keys() - raw.keys()),
        belowLot=sum(book["equity"] * w < raw[c].close * (200 if c.startswith(("688","689")) else 100) + MIN_COMMISSION
                     for c, w in weights.items() if c in raw and c not in book["positions"]),
    )
    if track:
        book["crossTargets"] = weights
        book["crossPlan"].update(
            targetExposure=sum(weights.values()),
            belowLotWeight=sum(w for c, w in weights.items() if c in raw and c not in book["positions"]
                               and book["equity"] * w < one_lot_cost(c, raw[c].close)),
            missingRawWeight=sum(weights[c] for c in weights.keys() - raw.keys()),
        )
        book["crossPlan"]["belowLot"] = sum(
            book["equity"] * w < one_lot_cost(c, raw[c].close)
            for c, w in weights.items() if c in raw and c not in book["positions"]
        )


def expire_weight_plan(book, as_of, next_day, published):
    plan = book.get("crossPlan", {})
    if not plan.get("targetExecution") or plan.get("consumed") or plan["day"] > as_of:
        return []
    plan["consumed"] = True
    codes = sorted(requested_codes(book))
    if not codes:
        return []
    events = [dict(code=code, action="未成交", fillStatus="UNFILLED", reason="开盘撮合窗口已过",
                   available=plan["day"] + "T09:30:00+08:00",
                   side=(plan.get("remaining") or {}).get(code)) for code in codes]
    timely = next_day is not None and published < datetime.combine(next_day, time(9, 30), SHANGHAI)
    retry = plan["day"] == as_of and plan.get("remaining") is None and not plan.get("retryAttempt") and timely
    book["lastMissedTargetPlan"] = dict(day=plan["day"], count=len(codes), retried=str(next_day) if retry else None)
    if retry:
        freeze_weights(book, book["crossTargets"], as_of, next_day, published, retry_attempt=True)
    return events


def prospective_suspensions(paper, account, book, raw, day, cache):
    """Only newly enrolled mechanisms opt into raw suspension marks. Never read trial caches."""
    missing = book["positions"].keys() - raw.keys()
    if not missing:
        return {}
    with paper.db() as db:
        enabled = db.execute("""SELECT 1 FROM paper_version WHERE id=?
            AND json_type(history,'$.crossResearch.validation.mechanism')='text'""", (account,)).fetchone()
    if not enabled:
        return {}
    provider = BaostockSuspensionProvider()
    for code in sorted(missing - cache.keys()):
        symbol = code + (".SH" if code.startswith("6") else ".SZ")
        try:
            response = provider.fetch(symbol, day)
            price = provider.confirmed_close(response, symbol, day)
            cache[code] = (dict(close=price, source=provider.source, captured=now().isoformat(), response=response)
                           if price is not None else None)
        except (ProviderError, ValueError):
            cache[code] = None
    return {c: cache[c] for c in sorted(missing) if cache[c]}


def dated_inputs(root, signal, panel, day, frame):
    """Share exactly one pre-decision observation for each pair, including any failure."""
    if signal == "CONTRACTS_V1":
        try:
            if not frame:
                raise ValueError("缺少流动性截面")
            sessions = sorted(panel.index)
            archive = cross_contracts.load(root, sessions, day, day)
            report = cross_contracts.evidence(archive, sessions, day, panel.members[day])
            rows = cross_contracts.attach(frame, report)
        except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
            log.warning("订单事件或新闻时间不可核验", exc_info=True)
            return {}, "等待可核验的新闻版本及选股截面，保留原持仓", {}
        return rows, None, dict(contracts=report)
    if signal in FLOW_WINDOWS:
        length = FLOW_WINDOWS[signal]
        try:
            options = {"length": length} if length != 3 else {}
            coverage = asyncio.run(cross_flows.prospective(root, day, frame, sorted(panel.index), now, **options))
        except (OSError, ValueError, KeyError, TypeError):
            log.warning("资金流快照不可用，本轮不生成委托", exc_info=True)
            coverage = dict(screened=len(frame), complete=0, dates=[])
        evidence = dict(flowCoverage=dict(coverage, day=day))
        if not cross_flows.usable(coverage):
            return {}, f"等待前 {length} 个交易日资金流覆盖达到 90%，保留原持仓", evidence
        if signal == "MIGRATION_V1":
            report = cross_migration.attach(frame)
            if not report:
                return {}, "等待至少两个可比较行业，保留原持仓", evidence
            evidence["migration"] = {k: v for k, v in report.items() if k != "stocks"}
        return frame, None, evidence
    return frame, None, {}


def evening(paper, rows, stamp, *, refreshed=None):
    day = previous_session(stamp.date() + timedelta(days=int(stamp.hour >= 17)))
    if not day:
        return
    next_day = next_session(day)
    if next_day is not None and stamp >= datetime.combine(next_day, time(9, 30), SHANGHAI):
        return
    end = datetime.combine(day, time(15), SHANGHAI)
    as_of = str(day)
    selected = []
    for row in rows:
        spec = json.loads(row["spec"])
        cadence = spec["rule"]["crossCadence"]
        cache = (refreshed or {}).get(row["id"]) or json.loads(row["book"])
        if "diagnosisTrial" in cache and row["started"] >= end.isoformat():
            # Both new books must start from a cash-only close after registration.
            continue
        plan_due = next_day is not None and (
            cache.get("crossPeriod") != repr(period(as_of, cadence)) or cache.get("crossRetry")
        )
        if plan_due or row["id"] in (refreshed or {}) or (row["started"] < end.isoformat() and cache.get("crossMarkDay") != as_of):
            selected.append((row, spec, cache, plan_due))
    if not selected:
        return
    root = paper.path.parent
    raw, benchmark = alpha_forward_prices.equity_session(root, as_of)
    source = "TDX_OFFICIAL_DAILY_PACKAGE" if benchmark else "DAILY_BARS"
    missing = {b["crossIndexBaseDay"] for _, _, b, _ in selected
               if b.get("crossIndexBaseDay") and not b.get("crossIndexBase")}
    if not benchmark:
        missing.add(as_of)
    prices = performance_ledger.benchmark_prices(paper.index_store, sorted(missing))
    benchmark = benchmark or prices.get(as_of)
    markets, panels, shortlists, statuses = {}, {}, {}, {}
    pending_signal_sets = {spec["rule"].get("crossSignalSet") for _, spec, book, due in selected if due or book["pending"]}
    if next_day is not None and pending_signal_sets:
        prices = validation_additions(root, as_of)
        shared = {}
        for signal_set in pending_signal_sets:
            panel_type = {"ALPHA_V1": ResearchPanel, "ALPHA_V2": ClockedPanel}.get(signal_set, CrossPanel)
            if panel_type not in shared:
                panel = panel_type(root, paper.index_store, as_of, as_of, close_prices=prices)
                shared[panel_type] = panel, panel.rows(as_of)
            panels[signal_set], markets[signal_set] = shared[panel_type]
    # Allow unrelated accounts to finish first if the prospective flow source is slow.
    selected.sort(key=lambda item: FLOW_WINDOWS.get(item[1]["rule"].get("crossSignalSet"), 0))
    waiting = {}
    for row, spec, book, due in selected:
        origin = book.get("crossIndexBaseDay")
        if not book.get("crossIndexBase") and prices.get(origin):
            book["crossIndexBase"] = prices[origin]
        point = None
        trial = book.get("costTrial")
        planned_day = book.get("crossPlan", {}).get("day")
        marked_open = (book.get("last") or "")[:16] == as_of + "T09:35"
        missed = expire_weight_plan(book, as_of, next_day, stamp)
        if (row["started"] < end.isoformat() and book.get("crossMarkDay") != as_of
                and (not trial or as_of >= trial["firstDay"])):
            suspended = prospective_suspensions(paper, row["id"], book, raw, day, statuses)
            marks = raw | {c: SimpleNamespace(close=item["close"]) for c, item in suspended.items()} if suspended else raw
            point = settle(book, marks, end, spec["capital"], benchmark, source)
            if suspended:
                point["suspensions"] = suspended
            if book.get("signalEvidence"):
                point["signalEvidence"] = book.pop("signalEvidence")
            point["events"].extend(missed)
            if trial and (missed or (planned_day != as_of and not marked_open)):
                point["trialGap"] = True
            if book["pending"] and book.get("crossPlan", {}).get("day", "9999") <= as_of:
                point["events"] = [dict(o, action="未成交", reason="开盘撮合窗口已过") for o in book["pending"]]
                book["pending"] = []
                book["crossRetry"] = True
                due = True
            forward_attribution.record_marks(book, point)
            if spec["rule"].get("crossPortfolioAware") and "personalProfile" not in book:
                earned = research_rights.earned_cash(book, as_of)
                if earned:
                    point["earnedCash"] = earned
        if next_day is None:
            # Settlement depends only on today's evidence. Never guess the next opening.
            status = f"{as_of} 已收盘，下一交易日历待核验，未生成开盘计划"
            write_matched(paper, waiting, row, book, status, point)
            continue
        rule = spec["rule"]
        market = markets.get(rule.get("crossSignalSet"), {})
        selection_error = None
        evidence = {}
        has_market = bool(market)
        if due and has_market and rule.get("crossUniverse"):
            key = (rule.get("crossSignalSet"), rule["crossUniverseMode"], rule.get("crossPortfolioAware", False),
                   json.dumps(rule["crossUniverse"], sort_keys=True))
            if key not in shortlists:
                selection = DatedSelection(root, UniverseScreen.model_validate(rule["crossUniverse"]), rule["crossUniverseMode"])
                frame = selection.apply(market, as_of, fill=rule.get("crossPortfolioAware", False))
                signal = rule.get("crossSignalSet")
                if signal in DATED_INPUTS.values():
                    shortlists[key] = dated_inputs(root, signal, panels[signal], as_of, frame)
                else:
                    missing = selection.sessions[as_of]["candidates"] and not frame
                    shortlists[key] = frame, "初筛名单缺少完整五分钟行情，等待补齐" if missing else None, {}
            market, selection_error, evidence = shortlists[key]
            if "flowCoverage" in evidence:
                book["flowCoverage"] = evidence["flowCoverage"]
        if due and has_market and not selection_error:
            # Start the benchmark at the preceding close even before the first marked portfolio day.
            anchor_index(book, as_of, benchmark)
            with PythonStrategy(rule["code"], rule["image"]) as runtime:
                runner = runtime
                if "personalProfile" in book:
                    runner = personal_micro.runtime_for(
                        runtime, Profile.model_validate(book["personalProfile"]), rule, trial)
                planned = prepare_orders(book, market, raw, as_of, next_day, runner, spec["capital"], now, end,
                                         capital_aware=rule.get("crossCapitalAware", False),
                                         control=rule.get("crossControl", False) and not rule.get("crossParentControl"),
                                         target_aware=rule.get("crossTargetExecution", False),
                                         portfolio_aware=rule.get("crossPortfolioAware", False),
                                         panel=panels.get(rule.get("crossSignalSet")))
            if planned:
                if "migration" in evidence or "contracts" in evidence:
                    book["signalEvidence"] = dict(day=as_of, **evidence)
                book["crossPeriod"] = repr(period(as_of, rule["crossCadence"]))
                book.pop("crossRetry", None)
        status = "等待当日公开估值及日线" if due and not has_market else "日频计划已检查，等待下一交易日"
        if selection_error:
            status = selection_error
        write_matched(paper, waiting, row, book, status, point)


async def closing_rights(paper, rows, stamp):
    day = previous_session(stamp.date() + timedelta(days=int(stamp.hour >= 17)))
    if not day:
        return {}
    as_of = day.isoformat()
    closing = datetime.combine(day, time(15), SHANGHAI).isoformat()
    resolved, pairs = {}, {}
    for row in rows:
        book = json.loads(row["book"])
        new_mark = book.get("crossMarkDay") != as_of
        if row["started"] < closing and new_mark and (book["positions"] or research_rights.has_pending(book)):
            await research_rights.refresh_closing(paper, book, as_of)
            resolved[row["id"]] = book
        elif (not new_mark and book.get("personalProfile") and research_rights.has_pending(book)
              and await personal_rights.confirm_empty(paper, book, as_of, stamp)):
            resolved[row["id"]] = book
        if book.get("costTrial"):
            pairs.setdefault(book["costTrial"]["job"], {})[row["id"]] = book
    for pair in pairs.values():
        if pair.keys() & resolved.keys():
            resolved.update(pair)
    return resolved


async def run(paper, stop, *, review=None):
    from . import cross_opening

    next_review = None
    rights_cursor = ""
    while not stop.is_set():
        stamp = now()
        try:
            if review is None and time(9, 29) <= stamp.time() < time(9, 40):
                await cross_opening.execute(paper, accounts(paper), stamp)
            elif opening_window(stamp):
                await execute_open(paper, accounts(paper), stamp)
            elif (stamp.hour >= 17 or stamp.hour < 9) and (next_review is None or stamp >= next_review):
                next_review = stamp + timedelta(minutes=5)
                rows = accounts(paper)
                refreshed = await closing_rights(paper, rows, stamp)
                await asyncio.to_thread(review or evening, paper, rows, stamp, refreshed=refreshed)
                if review is None:
                    day = previous_session(stamp.date() + timedelta(days=int(stamp.hour >= 17)))
                    if day:
                        cross_opening.prepare(paper, next_session(day))
                        rights_cursor = await cross_rights.recover(paper, str(day), rights_cursor)
        except Exception:
            log.exception("沪深日频组合处理失败")
        try:
            delay = cross_opening.delay(now()) if review is None else (8 if opening_window(stamp) else 30)
            await asyncio.wait_for(stop.wait(), delay)
        except TimeoutError:
            pass
