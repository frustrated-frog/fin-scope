"""Prospective, independently funded cohorts for the two frozen AI research accounts."""
from datetime import datetime, time, timedelta
from itertools import combinations
import json

from ..forecast.trading_calendar import next_session
from . import allocation_options
from .engine import INTERVAL, advance, money, new_book, sellable_shares
from .investment_budget import target_shares

ACCOUNTS = {17: "AI_TREND", 18: "AI_DEFENSIVE"}
ARMS = ("cash", "original", "lots")
SCHEMA = """
    CREATE TABLE IF NOT EXISTS paper_allocation_observation (
        version INTEGER NOT NULL, formed TEXT NOT NULL, at TEXT NOT NULL,
        settled INTEGER NOT NULL, state TEXT NOT NULL,
        PRIMARY KEY(version, formed)
    );
    CREATE INDEX IF NOT EXISTS paper_allocation_observation_active
        ON paper_allocation_observation(version, settled);
"""


def supports(version, recipe):
    return recipe is not None and ACCOUNTS.get(version) == recipe.family


def affordable_weight(code, price, cap, capital, held_shares=0):
    lot = 200 if code.startswith(("688", "689")) else 100
    shares = target_shares(code, cap, capital, price)
    while shares > held_shares and (
        shares * price + sum(allocation_options.quote_cost(shares - held_shares, price)) > capital * cap
    ):
        shares -= lot
    return shares * price / capital


def lot_option(book, codes, signals, history, recipe, at, refs):
    for count in range(min(recipe.holdings, len(codes)), 0, -1):
        for group in combinations(codes, count):
            cap = min(recipe.maxWeight, recipe.exposure / count)
            ceilings = {c: affordable_weight(c, book["marks"][c], cap, book["equity"]) for c in group}
            if not all(ceilings.values()):
                continue
            full = allocation_options.build(
                book, ceilings, signals, history, recipe, at, refs, require_positive_edge=False
            )[-1]
            if full["blocked"] is None and all(full["shares"].get(code, 0) > 0 for code in group):
                return full, dict.fromkeys(group, cap)
    return {"shares": {}, "changes": []}, {}


def arm(option, ceilings, capital, available, fee_limit, *, original=False):
    book = new_book(capital)
    for leg in option["changes"]:
        code = leg["code"]
        order = dict(
            code=code, side="BUY", maxShares=leg["delta"], budget=money(capital * ceilings[code]),
            maxFeeBps=fee_limit, available=available.isoformat(), reason="冻结同批信号的观察入场",
        )
        if original:
            order["planAt"] = available.isoformat()
        book["pending"].append(order)
    return dict(book=book, targets=option["shares"], events=[], issues=[])


def create(point, history, recipe, capital, at, seen):
    selection = point.get("selection", {})
    evidence = selection.get("ai", {}).get("evidence", {})
    if at.strftime("%H:%M") != "14:45" or not evidence.get("ceilings"):
        return None
    signals = selection.get("signals", {})
    expires = {s["expires"] for s in signals.values()}
    if len(expires) != 1 or not next(iter(expires)):
        return None
    due = datetime.fromisoformat(next(iter(expires)))
    if due <= at:
        return None
    ceilings = {c: w for c, w in evidence["ceilings"].items() if c in signals and c in history and w > 0}
    if not ceilings:
        return None
    codes = sorted(ceilings, key=lambda c: (-signals[c]["score"], c))
    seed = new_book(capital)
    seed["marks"] = {c: history[c][-1].close for c in codes}
    refs = {signals[c]["id"]: evidence["candidates"].get(c, {}).get("referencePrice") for c in codes}
    options = allocation_options.build(seed, ceilings, signals, history, recipe, at, refs)
    original = allocation_options.rule_choice(options)
    lots, lot_caps = lot_option(seed, codes, signals, history, recipe, at, refs)

    cases = {}
    for code in codes:
        # Observe the standalone opportunity within the same single-stock and account caps.
        one, cap = lot_option(seed, [code], signals, history, recipe, at, refs)
        leg = arm(one, cap, capital, seen, recipe.maxFeeBps)
        if not leg["targets"]:
            leg["issues"].append("单股可用预算、费用、行情或风险约束未通过")
        cases[code] = leg

    return dict(
        formed=at.isoformat(), available=seen.isoformat(), signalAt=evidence.get("signalAt"),
        due=due.isoformat(), capital=capital, through=at.isoformat(), settled=False,
        deadline=datetime.combine(next_session(due.date()) or due.date() + timedelta(days=7),
                                  time(15), due.tzinfo).isoformat(),
        originalOption=original["key"], originalBlocks={o["key"]: o["blocked"] for o in options[1:]},
        originalLimits={o["key"]: o["limits"] for o in options[1:]},
        ranked=codes, arms=dict(
            cash=arm(options[0], {}, capital, seen, recipe.maxFeeBps),
            original=arm(original, ceilings, capital, seen, recipe.maxFeeBps, original=True),
            lots=arm(lots, lot_caps, capital, seen, recipe.maxFeeBps),
        ), candidates=cases,
    )


def no_decision(*_):
    return {}, {}


def tick_arm(leg, history, action_windows, formed, due, at, seen, capital):
    book = leg["book"]
    relevant = leg["targets"].keys() | book["positions"].keys()
    if not relevant:
        return
    observed = {c: history[c] for c in relevant if c in history and history[c][-1].observed_at == at}
    # Exclude cohorts with company actions the research observation cannot value consistently.
    for code in book["positions"]:
        window = action_windows.get(code, {})
        ex_date = window.get("exDate", "")
        if formed.date().isoformat() < ex_date <= at.date().isoformat():
            leg["issues"] = ["持有期间发生公司行为，本组收益不纳入比较"]
            return
        if window.get("through", "") < at.date().isoformat() or window.get("from", "") > formed.date().isoformat():
            observed.pop(code, None)
    if at >= due:
        book["pending"] = [order for order in book["pending"] if order["side"] == "SELL"]
    point = advance(book, None, observed, at, seen, capital, universe=sorted(relevant), decide=no_decision)
    leg["events"].extend(dict(at=at.isoformat(), **e) for e in point["events"])
    if at < due or at.strftime("%H:%M") >= "14:55":
        return
    pending = {order["code"] for order in book["pending"]}
    for code, position in book["positions"].items():
        quantity = sellable_shares(position, at.date().isoformat())
        if code in observed and code not in pending and quantity:
            book["pending"].append(dict(
                code=code, side="SELL", maxShares=quantity, available=seen.isoformat(), reason="预设信号到期退出",
            ))


def tick(state, history, action_windows, at, seen):
    formed, due = (datetime.fromisoformat(state[key]) for key in ("formed", "due"))
    legs = [*state["arms"].values(), *state["candidates"].values()]
    for leg in legs:
        if not leg["issues"]:
            tick_arm(leg, history, action_windows, formed, due, at, seen, state["capital"])
    if at.isoformat() >= state["deadline"]:
        for leg in legs:
            if leg["book"]["positions"] and not leg["issues"]:
                leg["issues"].append("退出窗口内未完成，收益缺失")
    state["through"] = at.isoformat()
    if at >= due:
        state["settled"] = all(leg["issues"] or not leg["book"]["positions"] for leg in legs)


def observe(db, version, point, history, action_windows, recipe, capital, at, seen):
    if not supports(version, recipe) or not at <= seen < at + INTERVAL or at.date() != seen.date():
        return
    stamp = at.isoformat()
    db.execute("BEGIN IMMEDIATE")
    for formed, encoded in db.execute("""
        SELECT formed,state FROM paper_allocation_observation WHERE version=? AND settled=0 AND at<?
    """, (version, stamp)).fetchall():
        state = json.loads(encoded)
        tick(state, history, action_windows, at, seen)
        db.execute("UPDATE paper_allocation_observation SET at=?,settled=?,state=? WHERE version=? AND formed=?",
                   (stamp, state["settled"], json.dumps(state, ensure_ascii=False), version, formed))
    state = create(point, history, recipe, capital, at, seen)
    if state:
        db.execute("INSERT OR IGNORE INTO paper_allocation_observation VALUES(?,?,?,?,?)",
                   (version, stamp, stamp, False, json.dumps(state, ensure_ascii=False)))


def details(leg, capital, matured, day, *, candidate=False):
    book = leg["book"]
    events = [e for e in leg["events"] if not day or e["at"][:10] <= day]
    fills = [e for e in events if e["action"] == "成交"]
    absent = matured and leg["targets"] and not fills
    if leg["issues"] and (matured or not leg["targets"]):
        status = leg["issues"][0]
    elif absent:
        status = "入场未成交"
    else:
        status = "已结算" if matured else "观察中"
    usable = matured and not leg["issues"] and not book["positions"] and not (candidate and absent)
    return dict(
        net=book["cash"] / capital - 1 if usable else None,
        fees=money(sum(e["fee"] for e in fills)), fills=len(fills), status=status, targets=leg["targets"],
        events=events[-20:],
    )


def report(db, version, day):
    rows = []
    for state, in db.execute("""
        SELECT state FROM paper_allocation_observation WHERE version=? AND formed<?
        ORDER BY formed DESC LIMIT 20
    """, (version, day + "Z" if day else "9999")):
        cohort = json.loads(state)
        # Viewing an earlier session must not show exits that had not yet occurred.
        matured = bool(cohort["settled"] and (not day or cohort["through"][:10] <= day))
        rows.append(dict(
            formed=cohort["formed"], due=cohort["due"], capital=cohort["capital"], signalAt=cohort["signalAt"],
            originalOption=cohort["originalOption"], originalBlocks=cohort["originalBlocks"],
            originalLimits=cohort["originalLimits"], settled=matured,
            arms={k: details(cohort["arms"][k], cohort["capital"], matured, day) for k in ARMS},
            candidates={c: details(leg, cohort["capital"], matured, day, candidate=True) for c, leg in cohort["candidates"].items()},
        ))
    return rows
