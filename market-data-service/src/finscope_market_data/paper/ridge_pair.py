"""Prospective Ridge allocation comparison; each tick is committed with both books by PaperLab."""
from collections import Counter
from datetime import datetime
from math import isfinite

from ..forecast.trading_calendar import previous_session
from .actions import apply_entitlements
from .engine import INTERVAL, mark_portfolio, money
from .ridge_signal_study import candidate_values, predict
from .signal_portfolios import PortfolioStudy, entry_plan, funding_weights, match


# The version identifier freezes the trading convention even if PortfolioStudy defaults change.
POLICY = "RIDGE_SCORE_EQUAL_V1"
TERMS = PortfolioStudy(factor="Ridge", capitals=[100000], counts=[3], hold_days=[3],
                       signal_clock="14:45", exit_clock="09:35", methods=["SCORE", "EQUAL"], exposure=.96)


def due_orders(book, day, holding):
    cutoff = day
    for _ in range(holding):
        cutoff = previous_session(cutoff)
        if cutoff is None:
            return {}
    limit = cutoff.isoformat()
    quantities = {code: sum(q for bought, q in pos["lots"] if bought <= limit)
                  for code, pos in book["positions"].items()}
    return {c: q for c, q in quantities.items() if q}


def leg_tick(book, method, history, quotes, end, codes, capital, ranked, resumed_at):
    clock = end.strftime("%H:%M")
    day = end.date()
    events = []
    blocked = Counter()
    consumed = Counter()
    for code, bar in quotes.items():
        apply_entitlements(book, code, getattr(bar, "actions", ()))
    if clock == TERMS.exit_clock:
        # The lot's maturity is fixed on purchase. Submit due quantities to the opening auction window.
        sells = due_orders(book, day, TERMS.hold_days[0])
        opening = (end - INTERVAL).isoformat()
        # A resumed account can only act on an opening reached while the account was active.
        available = max(opening, resumed_at or opening)
        match(book, sells, "SELL", quotes, end, blocked, consumed, events=events, available=available)
        for event in events:
            event.setdefault("reason", "三日持有到期，按预定开盘退出")
    for order in book["pending"][:]:
        at = order["entryAt"]
        if end.isoformat() < at:
            continue
        book["pending"].remove(order)
        if end.isoformat() != at:
            events.append(dict(order, action="未成交", reason="已错过指定五分钟入场行情"))
            continue
        fills = []
        match(book, {order["code"]: order["maxShares"]}, "BUY", quotes, end, blocked, consumed,
              plan_at=order["planAt"], available=order["available"], events=fills)
        events.extend({**order, **event} for event in fills)

    _, nav, benchmark = mark_portfolio(book, history, end, codes)
    selected = {}
    if clock == TERMS.signal_clock:
        selected, _ = funding_weights(ranked, {}, method)
        shares = entry_plan(book, selected, quotes, TERMS, TERMS.hold_days[0], True, book["marks"], blocked)
        target = datetime.combine(day, datetime.strptime(TERMS.entry_clock, "%H:%M").time(), end.tzinfo)
        for code, quantity in shares.items():
            order = dict(side="BUY", code=code, maxShares=quantity, planAt=end.isoformat(), entryAt=target.isoformat(),
                         rank=list(ranked).index(code) + 1, score=ranked[code], weight=selected[code],
                         reason="按尾盘排名配置当日批次，剩余预算按整手分配")
            book["pending"].append(order)
    book.update(equity=nav, last=end.isoformat())
    return dict(at=end.isoformat(), equity=nav, benchmark=money(benchmark * capital), cash=book["cash"],
                fees=book["fees"], fills=book["fills"], scores=ranked, weights=selected, events=events,
                holdings={c: sum(q for _, q in p["lots"]) for c, p in book["positions"].items()},
                stale=book["stale"], blocked=dict(blocked), reason="尾盘评分配置配对模拟")


def advance_pair(book, histories, end, decision_clock, codes, capital):
    policy = book["ridgeAllocation"]
    verified = {code: rows[-1].model_copy(update={"actionsVerified": True}) for code, rows in histories.items()
                if book.get("actionWindows", {}).get(code, {}).get("through") == end.date().isoformat()
                and rows[-1].observed_at == end}
    history = {c: [b] for c, b in verified.items()}
    scores = {}
    signal = end.strftime("%H:%M") == TERMS.signal_clock and end.date().isoformat() >= policy["firstSession"]
    if signal:
        for code, bar in verified.items():
            for _, values in candidate_values(code, [bar], policy["joined"][code], policy["firstSession"], None, policy["model"]):
                score = predict(policy["model"], values)
                if isfinite(score):
                    scores[code] = score
    ranked = dict(sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))[:TERMS.counts[0]])
    legs = []
    for ledger, method in ((book, "SCORE"), (book["control"], "EQUAL")):
        legs.append(leg_tick(ledger, method, history, verified, end, codes, capital, ranked, book.get("resumedAt")))
    if signal:
        available = decision_clock().isoformat()
        for ledger, tick in zip((book, book["control"]), legs):
            for order in ledger["pending"]:
                order["available"] = available
                tick["events"].append(dict(order, action="信号"))
    main, control = legs
    main.update(control=control["equity"], controlEvents=control["events"],
                controlLedger={k: control[k] for k in ("cash", "fees", "fills", "holdings", "stale", "weights", "blocked")})
    return main
