"""Prospective daily books settle only plans frozen before the live opening."""
import asyncio
from datetime import datetime, time, timedelta
import json
import logging

from ..forecast.trading_calendar import next_session, previous_session
from ..research_panel import stock_key
from ..risk_factors import BENCHMARK
from . import alpha_forward_prices, forward_attribution, research_rights
from .alpha_daily import get
from .cross_panel import CrossPanel, period
from .engine import MIN_COMMISSION, SHANGHAI, advance, money, valid_bar
from .opening_feed import attach_quote_audit, opening_window, ready_to_match
from .python_runtime import PythonStrategy

log = logging.getLogger(__name__)


def now():
    return datetime.now(SHANGHAI)


def accounts(paper):
    with paper.db() as db:
        return db.execute("""SELECT a.*,v.spec FROM paper_account a JOIN paper_version v USING(id)
            WHERE a.lifecycle='RUNNING' AND json_type(v.spec,'$.rule.crossCadence')='text'""").fetchall()


def write(paper, row, book, status, point=None):
    with paper.db() as db:
        updated = db.execute("""UPDATE paper_account SET book=?,status=?,revision=revision+1
            WHERE id=? AND revision=? AND lifecycle='RUNNING'""",
                             (json.dumps(book, ensure_ascii=False, allow_nan=False), status, row["id"], row["revision"]))
        if updated.rowcount and point:
            db.execute("INSERT INTO paper_point VALUES(?,?,?)",
                       (row["id"], point["at"], json.dumps(point, ensure_ascii=False, allow_nan=False)))
        return bool(updated.rowcount)


def ticket(book, day, target, published):
    book["crossPlan"] = dict(day=str(target), asOf=day, frozen=published.isoformat())
    opening = datetime.combine(target, time(9, 30), SHANGHAI).isoformat()
    for order in book["pending"]:
        order.update(available=opening, frozenAt=published.isoformat())


def plan_valid(book, stamp):
    plan = book.get("crossPlan", {})
    day = str(stamp.date())
    return (plan.get("day") == day and bool(book["pending"])
            and plan.get("frozen", "9999") < day + "T09:30:00")


async def execute_open(paper, rows, stamp):
    plans = [(row, json.loads(row["book"])) for row in rows]
    plans = [(row, book) for row, book in plans if plan_valid(book, stamp)]
    codes = {order["code"] for _, book in plans for order in book["pending"]}
    if not codes:
        return
    bars, attempts = await paper.opening_feed.collect(codes, stamp, now)
    end = datetime.combine(stamp.date(), time(9, 35), SHANGHAI)
    bars = {c: bar for c, bar in bars.items()
            if valid_bar(bar) and bar.observed_at == end and not getattr(bar, "estimated_volume", False)}
    current = now()
    if not ready_to_match(codes, bars, stamp, current):
        return
    day = str(stamp.date())
    await asyncio.gather(*(research_rights.refresh(paper, book, day) for _, book in plans), return_exceptions=False)
    if not opening_window(now()):
        return
    for row, book in plans:
        spec = json.loads(row["spec"])
        requested = {o["code"] for o in book["pending"]}
        data = {code: [bars[code]] for code in requested & bars.keys()}
        point = advance(book, None, data, end, current, spec["capital"], decide=lambda *_: ({}, {}))
        point.update(benchmark=book.get("crossBenchmark", spec["capital"]), reason="冻结日频计划的开盘撮合")
        attach_quote_audit(point["events"], bars, attempts)
        point["stale"] = [c for c in book["positions"] if c not in data]
        book["stale"] = point["stale"]
        forward_attribution.record_marks(book, point)
        write(paper, row, book, "开盘撮合完成，等待有效收盘", point)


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


def settle(book, raw, end, capital, index):
    stale = []
    for code, position in book["positions"].items():
        if code in raw:
            position.update(price=raw[code].close, pricedAt=end.isoformat())
        else:
            stale.append(code)
    values = {c: p["price"] * sum(q for _, q in p["lots"]) for c, p in book["positions"].items()}
    book["equity"] = money(book["cash"] + book.get("dividendReceivable", 0.) + sum(values.values()))
    book["stale"] = stale
    if index:
        book.setdefault("crossIndexBase", index)
        book["crossBenchmark"] = money(capital * index / book["crossIndexBase"])
    book["crossMarkDay"] = str(end.date())
    book["last"] = end.isoformat()
    return dict(at=end.isoformat(), equity=book["equity"], cash=book["cash"],
                benchmark=book.get("crossBenchmark", capital), scores={}, stale=stale, events=[],
                holdings={c: sum(q for _, q in p["lots"]) for c, p in book["positions"].items()},
                reason="官方未复权收盘估值", unresolvedActions=research_rights.unresolved(book))


def prepare_orders(book, rows, raw, day, target, program, capital, clock, end):
    weights = program.decide_cross_section(rows, day)
    published = clock()
    if published >= datetime.combine(target, time(9, 30), SHANGHAI):
        return False
    if weights is None:
        return True
    # Explicit zero exits. An unpriced name and a frozen corporate-action claim keep their existing state.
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
    return True


def evening(paper, rows, stamp):
    day = previous_session(stamp.date() + timedelta(days=int(stamp.hour >= 17)))
    if not day:
        return
    next_day = next_session(day)
    if not next_day or stamp >= datetime.combine(next_day, time(9, 30), SHANGHAI):
        return
    end = datetime.combine(day, time(15), SHANGHAI)
    as_of = str(day)
    selected = []
    for row in rows:
        spec = json.loads(row["spec"])
        cadence = spec["rule"]["crossCadence"]
        cache = json.loads(row["book"])
        plan_due = cache.get("crossPeriod") != repr(period(as_of, cadence)) or cache.get("crossRetry")
        if plan_due or (row["started"] < end.isoformat() and cache.get("crossMarkDay") != as_of):
            selected.append((row, spec, cache, plan_due))
    if not selected:
        return
    root = paper.path.parent
    raw = alpha_forward_prices.equity_closes(root, as_of)
    recent = paper.index_store.daily_history_as_of(BENCHMARK, as_of, 1)
    benchmark = next((b.close for b in recent if b.trade_date == as_of and b.is_complete and b.close > 0), None)
    market = {}
    if any(due or book["pending"] for _, _, book, due in selected):
        panel = CrossPanel(root, paper.index_store, as_of, as_of,
                           close_prices=validation_additions(root, as_of))
        market = panel.rows(as_of)
    for row, spec, book, due in selected:
        point = None
        if row["started"] < end.isoformat() and book.get("crossMarkDay") != as_of:
            point = settle(book, raw, end, spec["capital"], benchmark)
            if book["pending"] and book.get("crossPlan", {}).get("day", "9999") <= as_of:
                point["events"] = [dict(o, action="未成交", reason="开盘撮合窗口已过") for o in book["pending"]]
                book["pending"] = []
                book["crossRetry"] = True
                due = True
            forward_attribution.record_marks(book, point)
        if due and market:
            rule = spec["rule"]
            # Start the benchmark at the preceding close even before the first marked portfolio day.
            if benchmark:
                book.setdefault("crossIndexBase", benchmark)
            with PythonStrategy(rule["code"], rule["image"]) as runtime:
                planned = prepare_orders(book, market, raw, as_of, next_day, runtime, spec["capital"], now, end)
            if planned:
                book["crossPeriod"] = repr(period(as_of, rule["crossCadence"]))
                book.pop("crossRetry", None)
        status = "等待当日公开估值及日线" if due and not market else "日频计划已检查，等待下一交易日"
        write(paper, row, book, status, point)


async def run(paper, stop):
    next_review = None
    while not stop.is_set():
        stamp = now()
        try:
            if opening_window(stamp):
                await execute_open(paper, accounts(paper), stamp)
            elif (stamp.hour >= 17 or stamp.hour < 9) and (next_review is None or stamp >= next_review):
                next_review = stamp + timedelta(minutes=5)
                await asyncio.to_thread(evening, paper, accounts(paper), stamp)
        except Exception:
            log.exception("沪深日频组合处理失败")
        try:
            await asyncio.wait_for(stop.wait(), 8 if opening_window(stamp) else 30)
        except TimeoutError:
            pass
