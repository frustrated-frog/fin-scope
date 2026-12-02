"""Evaluate frozen member versions against a portfolio without opening member accounts."""

import asyncio
from copy import deepcopy
from datetime import timedelta
import logging

from . import alpha, alpha_outcomes, capital_policy, classic_universe, strategy_ledger
from .classic_components import RESEARCH_FAMILIES, selection_clock
from .classic_recipe import expires_at
from .engine import INTERVAL
from .live_allocation import LiveAllocation
from .portfolio_risk import protect
from .python_runtime import PythonStrategy

log = logging.getLogger(__name__)


async def subscriptions(lab, portfolios, timelines, now):
    versions = {v for _, _, _, spec, _ in portfolios for v in spec.budgets()}
    with lab.db() as db:
        rules = {v: lab.spec(db, int(v)).rule for v in versions}
    codes = set()
    for rule in rules.values():
        base = rule.recipe.base
        if base not in timelines:
            timelines[base] = await asyncio.to_thread(classic_universe.schedule, lab, base, now, now - timedelta(days=1))
        for when in (now - INTERVAL, now):
            codes.update((classic_universe.as_of(timelines[base], when) or {}).get("codes", []))
    return rules, codes


def entries(spec, rules, timelines, end):
    return {v: classic_universe.as_of(timelines[rules[v].recipe.base], end) for v in spec.budgets()}


def produce(lab, version, rule, entry, history, state, at, clock, *, historical=False, risk_only=False):
    recipe = rule.recipe
    ai = recipe.family in RESEARCH_FAMILIES and not historical
    memory = state.setdefault("memberMemory", {}).setdefault(version, {})
    holdings = deepcopy(state["book"]["positions"])
    marks = state["marks"]
    for c, pos in holdings.items():
        pos["price"] = marks[c]
    # Legacy definitions generated their signals against the entire master book.
    book = dict(state["book"])
    book.update(memory, positions=holdings, marks=marks, pending=[], selectionBase=(entry or {}).get("codes", []))
    capital = state.get("initialCapital")
    if state.get("memberCapitalContext"):
        sleeve = strategy_ledger.valuation(state, version)
        units = sleeve["units"]
        if units <= 1e-9 or sleeve["equity"] <= 0:
            memory["intent"] = dict(at=at.isoformat(), expires=expires_at(at, recipe.rebalance).isoformat(),
                                    reason="策略当前没有可投资资本", targets={})
            memory.pop("riskUnits", None)
            memory.pop("riskState", None)
            return
        old_units = memory.get("riskUnits")
        if old_units and units and book.get("riskState"):
            book["riskState"]["peak"] *= units / old_units
        memory["riskUnits"] = units
        book.update(cash=sleeve["cash"], equity=sleeve["equity"], positions=strategy_ledger.member_positions(state,version),
                    fees=sleeve["fees"], realized=sleeve["realized"], dividendReceivable=sleeve["receivable"])
        capital = units
    selecting = selection_clock(recipe.family, recipe.rebalance, at.strftime("%H:%M"))
    if ai and not risk_only:
        alpha.issue_daily(book, history, entry, recipe, at, lambda: lab.alpha.for_version(int(version)))
        alpha_outcomes.capture_daily_references(book, history, at)
    issued = None
    if selecting and entry and not risk_only:
        with PythonStrategy(rule.code, rule.image, sdk_version=4) as runtime:
            policy = rule.capitalPolicy
            if policy:
                market = capital_policy.market_series(lab.index_store, at.date(), 5)
                runtime = capital_policy.ManagedSelection(runtime, policy.method, policy.leg, policy.fixed, market)
            if ai:
                runtime = LiveAllocation(runtime, recipe, lab.decision_url, use_daily_signals=True, clock=clock)
            runtime.decide(history, book, at, book["equity"])
        decision = book.get("strategyState", {}).pop("selection", {})
        if decision.get("at") == at.isoformat():
            issued = dict(at=decision["at"], expires=expires_at(at, recipe.rebalance).isoformat(),
                          reason=decision.get("skipped") or decision.get("optionReason") or "冻结策略选股与配置",
                          targets=None if decision.get("skipped") else decision["targets"])
            if ai and issued["targets"]:
                active = alpha.active_signals(book, at)
                issued["expiries"] = {c: active[c]["expires"] for c in issued["targets"] if c in active}
    if issued:
        memory["intent"] = issued
    intent = memory.get("intent")
    if intent or book["positions"]:
        marked = {c for c in book["positions"] if book.get("lastObserved", {}).get(c) == at.isoformat()}
        protection = protect(book, None, marked | history.keys(), at, recipe, bool(issued), capital, persistent=ai)
        for c, leg in (protection or {}).get("legs", {}).items():
            if leg.get("riskReason"):
                state.setdefault("pendingExits", {}).setdefault(c, {})[version] = leg["riskReason"]
                if not intent or intent["targets"] is None:
                    continue
                intent["targets"].pop(c, None)
                intent.setdefault("riskExits", {})[c] = leg["riskReason"]
        if intent and book.get("riskState", {}).get("halted"):
            intent["targets"] = {}
    for field in ("strategyState", "dailyAlpha", "dailyAlphaReferences", "lastAllocation", "riskState"):
        if field in book:
            memory[field] = book[field]


async def refresh(lab, spec, rules, entries_by_version, histories, state, at, clock):
    state.setdefault("initialCapital", spec.policy.capital)
    state["memberCapitalContext"] = spec.capitalPolicy is not None or spec.historyMode == "RULES"
    memory = state.setdefault("memberMemory", {})
    selecting = any(selection_clock(rules[v].recipe.family, rules[v].recipe.rebalance, at.strftime("%H:%M"))
                    or rules[v].recipe.family in RESEARCH_FAMILIES and at.strftime("%H:%M") in alpha.CLOCKS
                    for v in spec.budgets())
    raw = histories
    if selecting:
        enriched = await asyncio.gather(*(lab.features.attach(c, bars[-320:], at, daily_window=True)
                                          for c, bars in histories.items()), return_exceptions=True)
        histories = {c: bars for c, bars in zip(histories, enriched) if isinstance(bars, list) and bars}
    for v in spec.budgets():
        entry = entries_by_version[v]
        codes = set((entry or {}).get("codes", [])) | set(state["book"]["positions"])
        panel = {c: histories[c] for c in codes if c in histories}
        try:
            await asyncio.to_thread(produce, lab, v, rules[v], entry, panel, state, at, clock)
        except Exception:
            log.exception("组合成员版本 %s 信号计算失败", v)
            memory.setdefault(v, {})["intent"] = dict(at=at.isoformat(), expires=at.isoformat(), targets=None,
                                                       reason="本次策略信号计算失败")
            produce(lab, v, rules[v], entry, raw, state, at, clock, risk_only=True)
        publish(state, v, at)


def publish(state, v, at):
    memory = state["memberMemory"]
    intent = memory.get(v, {}).get("intent")
    if intent and intent["targets"] is not None and at.isoformat() < intent["expires"]:
        state.setdefault("signalTimes", {})[v] = intent["at"]
        state["signals"][v] = {c: w for c, w in intent["targets"].items()
                                if (intent.get("expiries", {}).get(c) or intent["expires"]) > at.isoformat()}
    else:
        state["signals"].pop(v, None)
