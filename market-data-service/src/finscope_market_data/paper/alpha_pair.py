"""Isolated, prospective A03 paper comparison. No broker orders."""

import asyncio
from copy import deepcopy
from datetime import date, datetime, timedelta
import json
import logging
from pathlib import Path
from zoneinfo import ZoneInfo
from pydantic import BaseModel, ConfigDict, Field
from ..forecast.trading_calendar import next_session, previous_session
from ..research_fundamentals import FinancialHistory
from .releases.manifest import verify
from .alpha_daily import get, save
from .alpha_tape import RawTape
from .alpha_forward_prices import ForwardTape, extend_panel
from .alpha_trials import Panel, lot
from .releases.rank_v1 import candidates
from .releases.allocation_v1 import Allocation, Target, shares, value, constraints, build_block
from .opportunity_accounts import transaction, filter_block
from . import research_rights
from .opening_feed import attach_quote_audit, opening_window, ready_to_match, record_attempts
from .engine import new_book, execute
from .research import DECISION_MODEL, QUANT_EFFORT, invoke_decision

ZONE = ZoneInfo("Asia/Shanghai")
FILE = "a03-research-pair.json"
CAP = 10000
ARMS = ("fixed", "managed")


def enroll(root):
    path = root / FILE
    if path.exists():
        return get(path)
    original = get(root / "alpha-daily/2026-12-02.json")
    if not original or "A03" not in original["spec"]["title"]:
        raise ValueError("缺少冻结的 A03 提案")
    now = datetime.now(ZONE)
    pair = dict(
        created=now.isoformat(),
        first=str(next_session(now.date())),
        spec=original["spec"],
        books={k: new_book(CAP) for k in ARMS},
        curve=[],
        plans={},
        status="已开户，等待完整收盘",
    )
    save(path, pair)
    return pair


def market_inputs(root, end, day, spec):
    panel = Panel(root, end)
    if panel.days[-1] != end:
        raise ValueError("指数未更新到上一交易日")
    extend_panel(root, panel, end)
    members = FinancialHistory(root, end, end).industries(end)
    panel.days.append(day)
    panel.build(len(panel.days) - 1, members, set(), None)
    if panel.cover[day][0] < max(30, 0.8 * panel.cover[end][0]):
        raise ValueError("收盘行情覆盖不足，暂缓定单")
    rows, missing = [], []
    tape = ForwardTape(root, RawTape(root, end, end))
    ranked = list(candidates(panel, day, "ai", spec))
    for code, sector, _, signal in ranked:
        price = tape.close(code, end)
        if price is None:
            missing.append(code)
            continue
        if price * lot(code) + 5 <= CAP * 2:
            rows.append(
                dict(code=code, name=panel.names.get(code, code), sector=sector, signal=signal, price=price)
            )
    if tape.errors or (missing and not rows and len(missing) == len(ranked)):
        raise ValueError("候选前收未复权行情不完整，等待重试")
    return rows, panel.index[end]["close"], missing


def prepare(root, pair, end, day, preview=False, ask=invoke_decision):
    verify()
    if not preview and day in pair.get("plans", {}):
        return
    universe, index, missing = market_inputs(root, end, day, pair["spec"])
    plan = dict(
        day=day, asOf=end, index=index, candidates=universe[:30], count=len(universe), status="已冻结",
        priceBasis="RAW_FIRST_5M", missingRawClose=missing,
    )
    plan["arms"] = {k: build_block(pair, k, universe, day, ask) for k in ARMS}
    at = datetime.now(ZONE)
    plan["frozen"] = at.isoformat()
    if preview:
        plan["status"] = "演练 · 无委托执行"
        pair["preview"] = plan
    elif plan["frozen"] < day + "T09:30" and day >= pair["first"]:
        pair["plans"][day] = plan
        pair["status"] = "盘前方案已冻结"
    save(root / FILE, pair)


def match_book(block, bars, day):
    book = deepcopy(block["book"])
    events = []
    for order in block["orders"]:
        o = dict(order)
        code = o["code"]
        pos = book["positions"].get(code)
        b = bars.get(code)
        reason = None
        if not b or getattr(b, "estimated_volume", False):
            reason = "缺少可信首根分钟线"
        elif o["side"] == "BUY":
            if not pos and (
                len(book["positions"]) >= 3
                or any(p["sector"] == o["sector"] for p in book["positions"].values())
            ):
                reason = "退出未完成或行业名额已占用"
            o["budget"] = min(o["budget"], max(0, block["equity"] / 3 - (shares(pos) * b.open if pos else 0)))
        e = (
            dict(o, action="未成交", reason=reason)
            if reason
            else execute(book, o, b, datetime.fromisoformat(day + "T09:35"))
        )
        if o["side"] == "BUY" and e["action"] == "成交":
            p = book["positions"][code]
            p.update(
                start=pos["start"] if pos else block["age"],
                sector=o["sector"],
                name=o["name"],
                mark=e["price"],
                entry=p["cost"] / shares(p),
            )
        events.append(e)
    return dict(book=book, events=events)


async def opening(root, pair, paper, now):
    day = now.date().isoformat()
    plan = pair["plans"].get(day)
    if not plan or "execution" in plan or not (now.hour == 9 and 35 <= now.minute < 40):
        return
    codes = {o["code"] for b in plan["arms"].values() for o in b["orders"]}
    clock = lambda: datetime.now(ZONE)
    bars, quotes = await paper.opening_feed.collect(codes, now, clock)
    stamp = clock()
    if record_attempts(plan, quotes):
        save(root / FILE, pair)
    if not ready_to_match(codes, bars, now, stamp):
        return
    traces = plan.get("openingQuoteAttempts", {})
    blocks = dict(zip(ARMS, await asyncio.gather(
        *(research_rights.adjusted(paper, plan["arms"][k], day) for k in ARMS)
    )))
    if not opening_window(clock()):
        return
    with transaction(root) as db:
        stamp = clock()
        if stamp.date() != now.date() or not opening_window(stamp):
            return
        result = {}
        for k,block in blocks.items():
            effective,cancelled=filter_block(db,"A03/"+k,plan.get("frozen"),block)
            result[k]=match_book(effective,bars,day)
            attach_quote_audit(result[k]["events"], bars, traces)
            result[k]["events"].extend(cancelled)
        plan.pop("openingQuoteAttempts", None)
        plan.update(execution=result,status="已撮合",matched=stamp.isoformat())
        pair["status"] = "开盘已撮合，等待收盘估值"
        pair["books"] = {k: v["book"] for k, v in result.items()}
        save(root / FILE, pair)


def rolling(pair, row):
    from calendar import monthrange

    d = date.fromisoformat(row["day"])
    boundary = d.replace(year=d.year - 1, day=min(d.day, monthrange(d.year - 1, d.month)[1])).isoformat()
    base = next((v for v in reversed(pair["curve"]) if v["day"] <= boundary), None)
    if base is None:
        if boundary < pair["created"][:10]:
            return None
        base = {"fixed": CAP, "managed": CAP, "index": pair["indexBase"]}
    return {k: 100 * (row[k] / base[k] - row["index"] / base["index"]) for k in ARMS}


def close(root, pair, end):
    cutoff = pair["curve"][-1]["day"] if pair["curve"] else pair["created"][:10]
    if cutoff >= end:
        return
    panel = Panel(root, end)
    if panel.days[-1] != end:
        raise ValueError("指数估值缺失")
    tape = RawTape(root, cutoff, end)
    for d in panel.days:
        if d <= cutoff or d < pair["first"]:
            continue
        prior = pair["curve"][-1] if pair["curve"] else {}
        plan = pair["plans"].setdefault(d, dict(day=d, status="未定单"))
        if not plan.get("execution"):
            plan["status"] = "漏跑 · 未补单"
        row = dict(day=d, index=panel.index[d]["close"])
        pair.setdefault("indexBase", panel.index[panel.days[panel.days.index(d) - 1]]["close"])
        contributions = {}
        for k, book in pair["books"].items():
            research_rights.capture(book,d)
            row[k + "Stale"] = []
            for c, p in book["positions"].items():
                raw = tape.close(c, d)
                if raw is not None:
                    p["mark"] = raw
                else:
                    row[k + "Stale"].append(c)
            marks = {c: round(shares(p) * p["mark"], 2) for c, p in book["positions"].items()}
            before = prior.get(k + "Marks", {})
            amounts = {c: marks.get(c, 0) - before.get(c, 0) for c in set(marks) | set(before)}
            for e in plan.get("execution", {}).get(k, {}).get("events", []):
                if e.get("action") == "成交":
                    c = e["code"]
                    gross = round(e["quantity"] * e["price"], 2)
                    amounts[c] = amounts.get(c, 0) + (gross if e["side"] == "SELL" else -gross) - e["fee"]
            for c, amount in amounts.items():
                contributions[c] = contributions.get(c, 0) + amount * (1 if k == "managed" else -1)
            row[k + "Marks"] = marks
            row[k] = round(value(book) + book.get("dividendReceivable",0), 2)
            row[k+"Weight"] = sum(marks.values())/row[k] if row[k] else None
            row[k+"Rights"] = research_rights.unresolved(book)
            row[k + "Halt"] = bool(prior.get(k + "Halt")) or row[k] <= 0.9 * max(
                [CAP] + [v[k] for v in pair["curve"]]
            )
            row[k + "Fees"] = book["fees"]
        row["gap"] = round(row["managed"] - row["fixed"], 2)
        row["change"] = round(row["gap"] - prior.get("gap", 0), 2)
        row["contributions"] = {
            c: round(v, 2) for c, v in sorted(contributions.items(), key=lambda entry: -abs(entry[1]))
        }
        row["rolling"] = rolling(pair, row)
        pair["curve"].append(row)
    save(root / FILE, pair)


async def maintain(root, paper, stop):
    root = Path(root)
    path = root / FILE
    while not stop.is_set():
        now = datetime.now(ZONE)
        delay = 5 if now.hour == 9 else 45
        if path.is_file():
            today = now.date()
            pair = get(path)
            try:
                if now.hour == 9 and 35 <= now.minute < 40:
                    await opening(root, pair, paper, now)
                    delay = 5
                elif now.hour >= 21 or now.hour < 9 or (now.hour == 9 and now.minute < 10):
                    end = previous_session(today + timedelta(days=int(now.hour >= 21)))
                    future = next_session(end) if end else None
                    if future and str(future) >= pair["first"] and str(future) not in pair["plans"]:
                        for book in pair["books"].values():
                            await research_rights.refresh(paper,book,str(end))
                        await asyncio.to_thread(close, root, pair, str(end))
                        await asyncio.to_thread(prepare, root, pair, str(end), str(future))
            except Exception as exc:
                pair["status"] = f"{now.isoformat(timespec='minutes')} 等待重试 · {type(exc).__name__}"
                save(path, pair)
                logging.getLogger(__name__).warning("A03 paired simulation: %s", type(exc).__name__)
                delay = 15 if now.hour == 9 else 600
        try:
            await asyncio.wait_for(stop.wait(), delay)
        except asyncio.TimeoutError:
            pass


if __name__ == "__main__":
    root = Path("data")
    pair = enroll(root)
    if not pair.get("preview"):
        end = previous_session(datetime.now(ZONE).date())
        prepare(root, pair, str(end), str(next_session(end)), preview=True)
