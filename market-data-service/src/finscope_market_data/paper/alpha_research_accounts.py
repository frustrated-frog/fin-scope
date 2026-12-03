"""Frozen A06/A07 prospective accounts. One writer; never synthesize historical fills."""

import asyncio
from collections import Counter
from datetime import datetime, timedelta
import fcntl
import logging
from pathlib import Path

from ..forecast.trading_calendar import next_session, previous_session
from ..research_fundamentals import FinancialHistory
from .alpha_catalysts import NewsArchive, FrozenNews
from .releases.manifest import verify
from .alpha_daily import get, save, ZONE
from .releases.signals_v1 import inputs as released_inputs, DURATION
from .alpha_open import match
from .alpha_replay import historical
from .releases.orders_v1 import plan_orders
from .alpha_tape import RawTape
from .alpha_forward_prices import ForwardTape, extend_panel
from .alpha_trials import Panel, START, SPLIT, END
from .opportunity_accounts import transaction, filter_block
from . import research_rights
from .opening_feed import attach_quote_audit, opening_window, ready_to_match, record_attempts
from .engine import new_book

FILE = "alpha-research-accounts-v1.json"
REFERENCE = "alpha-policy-history-v1.json"
KEYS = ("rev2", "event")
CAPITAL = 10000
HALT = 0.10
RISK_STOP = 0.06


def enroll(root, now):
    path = root / FILE
    if path.exists():
        return get(path)
    first = next_session(now.date())
    if not first:
        raise ValueError("交易日历未覆盖首次模拟日")
    ledger = dict(created=now.isoformat(), first=str(first), status="已开户，等待盘前方案", version=1,
                  books={k: new_book(CAPITAL) for k in KEYS}, plans={}, curve=[])
    save(path, ledger)
    return ledger


def inputs(root, panel, news):
    return released_inputs(panel, root, news)


def policy_reference(root):
    """Independent history at the same capital, drawdown stop, position stop and matching policy."""
    path = root / REFERENCE
    if path.exists():
        return
    panel = Panel(root, END)
    source = Path(get(root / "alpha-news-source.json")["path"])
    news = FrozenNews(root, source, panel.days[panel.days.index(START) - 6], END)
    ranks, weak, _ = inputs(root, panel, news)
    tape = RawTape(root, panel.days[panel.days.index(START) - 1], END)
    out = {}
    for phase, days in (("开发", [d for d in panel.groups if d < SPLIT]),
                        ("检验", [d for d in panel.groups if d >= SPLIT])):
        out[phase] = [historical(panel, tape, days, ranks[k], k, CAPITAL, DURATION[k], RISK_STOP,
                                 weak[k], halt_at=HALT) for k in KEYS]
    if tape.errors:
        raise ValueError("历史参考分钟源读取失败")
    save(path, dict(results=out, capital=CAPITAL, halt=HALT))


def settle(ledger, panel, tape, day):
    prev = ledger["curve"][-1]["day"] if ledger["curve"] else None
    if day < ledger["first"] or (prev and day <= prev):
        return
    plan = ledger["plans"].setdefault(day, dict(day=day))
    if not plan.get("execution"):
        plan["status"] = "漏跑 · 未补单"
    prior = panel.days[panel.days.index(day) - 1]
    ledger.setdefault("indexBase", panel.index[prior]["close"])
    row = dict(day=day, index=panel.index[day]["close"])
    for k, book in ledger["books"].items():
        research_rights.capture(book,day)
        stale = []
        for c, p in book["positions"].items():
            raw = tape.close(c, day)
            if raw is None:
                stale.append(c)
            else:
                p["mark"] = raw
        equity = round(book["cash"] + book.get("dividendReceivable",0) + sum(p["mark"] * sum(n for _, n in p["lots"])
                                          for p in book["positions"].values()), 2)
        peak = max([CAPITAL] + [r[k] for r in ledger["curve"]])
        row.update({k: equity, k + "Stale": stale,
                    k + "Halt": bool(ledger["curve"] and ledger["curve"][-1][k + "Halt"]) or equity <= peak * (1 - HALT)})
        row[k+"Weight"] = (equity-book["cash"]-book.get("dividendReceivable",0))/equity if equity else None
        row[k+"Fees"] = book["fees"]
        row[k+"Rights"] = research_rights.unresolved(book)
        book["equity"] = equity
    ledger["curve"].append(row)


def prepare(root, ledger, end, day):
    verify()
    panel = Panel(root, end)
    if not panel.days or panel.days[-1] != end:
        raise ValueError("等待上一交易日沪深 300 收盘行情")
    cutoff = ledger["curve"][-1]["day"] if ledger["curve"] else ledger["created"][:10]
    tape = ForwardTape(root, RawTape(root, min(cutoff, end), end))
    for d in panel.days:
        if d > cutoff:
            settle(ledger, panel, tape, d)
    save(root / FILE, ledger)
    if day in ledger["plans"] or day < ledger["first"]:
        return
    h = FinancialHistory(root, end, end)
    price_source = extend_panel(root, panel, end)
    # The previous shock uses its own prior-day membership and any missing, now-verified closes.
    panel.cover[end][0] = 0
    panel.build(len(panel.days) - 1, h.industries(panel.days[-2]), set(), None)
    panel.days.append(day)
    panel.build(len(panel.days) - 1, h.industries(end), set(), None)
    if panel.cover[day][0] < max(30, panel.cover[end][0] * 0.8) or not h.valuations.get(end):
        raise ValueError("等待足量收盘行情及当日估值证券名单")
    # Two consecutive signal dates reconstruct the previous shock before confirmation.
    panel.groups = {d: panel.groups[d] for d in (end, day)}
    news_path = Path(get(root / "alpha-news-source.json", {}).get("path", ""))
    if not news_path.is_file():
        raise ValueError("缺少当时可用的新闻库")
    ranks, weak, coverage = inputs(root, panel, NewsArchive(news_path, panel.days[-7], end))
    plan = dict(day=day, asOf=end, priceSource=price_source, coverage=coverage[day], accounts={}, candidates={})
    for k in KEYS:
        candidates = ranks[k][day]
        issues = Counter()
        current = ledger["curve"][-1] if ledger["curve"] else {}
        book = ledger["books"][k]
        orders = plan_orders(book, candidates, k, len(ledger["curve"]), current.get(k, CAPITAL), DURATION[k],
                             RISK_STOP, weak[k], current.get(k + "Halt", False), tape, end, day, panel.names, issues)
        reason = ("回撤触发组合风控，暂停新增头寸" if current.get(k + "Halt") else
                  f"冻结规则筛得 {len(candidates)} 只候选，按名额、行业、整手资金和退出条件生成 {len(orders)} 笔委托。"
                  if candidates or orders else "没有证券满足当日冻结信号，维持已有持仓及现金。")
        plan["accounts"][k] = dict(orders=orders, book=book, age=len(ledger["curve"]), issues=dict(issues), reason=reason)
        plan["candidates"][k] = [dict(code=c, sector=s, name=panel.names.get(c,c), signal=n) for c,s,n in candidates]
    if tape.errors:
        raise ValueError("未复权行情源失败，暂缓冻结")
    stamp = datetime.now(ZONE).isoformat()
    if stamp < day + "T09:30":
        plan.update(frozen=stamp, status="盘前方案已冻结")
        ledger["plans"][day] = plan
        ledger["status"] = plan["status"]
        save(root / FILE, ledger)


async def opening(root, ledger, paper, now):
    day = now.date().isoformat()
    plan = ledger["plans"].get(day)
    if (not plan or "execution" in plan or not plan.get("frozen") or plan["frozen"] >= day + "T09:30"
            or now.hour != 9 or not 35 <= now.minute < 40):
        return
    codes = {o["code"] for block in plan["accounts"].values() for o in block["orders"]}
    clock = lambda: datetime.now(ZONE)
    bars, quotes = await paper.opening_feed.collect(codes, now, clock)
    stamp = clock()
    if record_attempts(plan, quotes):
        save(root / FILE, ledger)
    if not ready_to_match(codes, bars, now, stamp):
        return
    traces = plan.get("openingQuoteAttempts", {})
    blocks = dict(zip(KEYS, await asyncio.gather(
        *(research_rights.adjusted(paper, plan["accounts"][k], day) for k in KEYS)
    )))
    if not opening_window(clock()):
        return
    with transaction(root) as db:
        stamp = clock()
        if stamp.date() != now.date() or not opening_window(stamp):
            return
        effective={}
        cancelled={}
        for k,block in blocks.items():
            effective[k],cancelled[k]=filter_block(db,("A06/" if k=="rev2" else "A07/")+k,plan.get("frozen"),block)
        result = match(dict(plan,accounts=effective), bars)
        for k, item in result.items():
            attach_quote_audit(item["orders"], bars, traces)
            item["orders"].extend(cancelled[k])
            for order in item["orders"]:
                p = item["book"]["positions"].get(order["code"])
                if p:
                    p["name"] = order["name"]
            ledger["books"][k] = item["book"]
        plan.pop("openingQuoteAttempts", None)
        plan.update(matched=stamp.isoformat(), execution=result, status="已撮合")
        ledger["status"] = "开盘已撮合，等待收盘估值"
        save(root / FILE, ledger)



async def maintain(root, paper, stop):
    root = Path(root)
    while not stop.is_set():
        now = datetime.now(ZONE)
        delay = 5 if now.hour == 9 else 60
        if (root / FILE).is_file():
            with (root / (FILE + ".lock")).open("a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    pass
                else:
                    ledger = get(root / FILE)
                    try:
                        if now.hour == 9 and 35 <= now.minute < 40:
                            await opening(root, ledger, paper, now)
                        elif now.hour >= 21 or now.hour < 9 or (now.hour == 9 and now.minute < 30):
                            end = previous_session(now.date() + timedelta(days=int(now.hour >= 21)))
                            future = next_session(end) if end else None
                            if future and str(future) >= ledger["first"] and str(future) not in ledger["plans"]:
                                for book in ledger["books"].values():
                                    await research_rights.refresh(paper,book,str(end))
                                await asyncio.to_thread(prepare, root, ledger, str(end), str(future))
                    except Exception as exc:
                        # Reload the last committed state. Never publish a partly marked day.
                        ledger = get(root / FILE)
                        detail = str(exc)[:90] if isinstance(exc, ValueError) else type(exc).__name__
                        ledger["status"] = f"{now:%m-%d %H:%M} 等待重试 · {detail}"
                        save(root / FILE, ledger)
                        logging.getLogger(__name__).exception("研究账户运行失败")
                        delay = 10 if now.hour == 9 else 180
        try:
            await asyncio.wait_for(stop.wait(), delay)
        except asyncio.TimeoutError:
            pass


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--enroll", action="store_true")
    parser.add_argument("--policy-reference", action="store_true")
    args = parser.parse_args()
    if args.policy_reference:
        policy_reference(args.data)
    if args.enroll:
        with (args.data / (FILE + ".lock")).open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            ledger = enroll(args.data, datetime.now(ZONE))
            print(f"{ledger['first']} · {len(ledger['books'])} 个独立研究账户")
