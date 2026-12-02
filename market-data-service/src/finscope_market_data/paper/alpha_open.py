"""Pre-open plans and one-shot paper fills. Missing opening windows never backfill."""

from copy import deepcopy
from datetime import date, datetime
from zoneinfo import ZoneInfo

from ..forecast.trading_calendar import next_session
from .alpha_trials import candidates, lot
from .engine import execute, new_book

ZONE = ZoneInfo("Asia/Shanghai")


def prepare(panel, record, day, stamp, raw_tape=None):
    if day <= record["enabled"] or stamp >= day + "T09:30" or record.get("plan", {}).get("day") == day:
        return
    previous = record["results"].get("前向模拟", [])
    spec = record["spec"]
    plans = {}
    for i, key in enumerate(("ai", "hold")):
        prior = previous[i] if previous else None
        book = prior["book"] if prior else new_book(10000)
        age = len(prior["curve"]) if prior else 0
        equity = prior["equity"] if prior else 10000
        orders = []
        plans[key] = dict(book=book, orders=orders, age=age)
        positions = book["positions"]
        sectors = set()
        halt = bool(prior and prior["dd"] >= 0.1)
        for c, p in positions.items():
            reason = (
                "账户回撤触及 10%，停止新开仓"
                if halt
                else "持有期满"
                if age - p["start"] >= spec["days"]
                else "收盘触发止损"
                if p["mark"] <= p["entry"] * (1 - spec["stop"] / 100)
                else ""
            )
            if key == "ai" and reason:
                orders.append(dict(side="SELL", code=c, sector=p["sector"], note=reason))
            else:
                sectors.add(p["sector"])
        if (key == "hold" and book["fills"]) or halt or len(sectors) >= 3:
            continue
        for c, s, _, note in candidates(panel, day, key, spec):
            if c in positions or s in sectors:
                continue
            price = raw_tape.close(c, panel.days[-2]) if raw_tape else panel.prices[panel.days[-2]][c].close
            if price is None or price * lot(c) + 5 > equity / 3:
                continue
            orders.append(dict(side="BUY", code=c, sector=s, note=note, budget=equity / 3))
            sectors.add(s)
            if len(sectors) >= 3:
                break
    for block in plans.values():
        for o in block["orders"]:
            o.update(available=day + "T09:30", name=panel.names.get(o["code"], o["code"]))
    record["plan"] = dict(day=day, stamp=stamp, accounts=plans)


def plan_next(root, panel, records):
    from ..research_fundamentals import FinancialHistory

    end = panel.days[-1]
    day = next_session(date.fromisoformat(end))
    if not day or not records:
        return
    day = str(day)
    from .alpha_forward_prices import extend_panel

    extend_panel(root, panel, end)
    members = FinancialHistory(root, end, end).industries(end)
    panel.days.append(day)
    panel.build(len(panel.days) - 1, members, set(), None)
    if panel.cover[day][0] < max(30, panel.cover[end][0] * 0.8):
        raise ValueError("次日可选范围不足上日八成，等待补数")
    for record in records:
        from .alpha_tape import RawTape

        raw = RawTape(root, end, end) if record.get("executionMethod") == "RAW_FIRST_5M" else None
        prepare(panel, record, day, datetime.now(ZONE).isoformat(), raw_tape=raw)


def match(plan, bars):
    out = {}
    for key, block in plan["accounts"].items():
        book = deepcopy(block["book"])
        events = []
        out[key] = dict(book=book, orders=events)
        for o in block["orders"]:
            c = o["code"]
            bar = bars.get(c)
            held = book["positions"]
            if not bar or getattr(bar, "estimated_volume", False):
                e = dict(o, action="未成交", reason="缺少可信开盘成交量")
            elif o["side"] == "BUY" and (
                len(held) >= 3 or any(p["sector"] == o["sector"] for p in held.values())
            ):
                e = dict(o, action="未成交", reason="未腾出持仓名额")
            else:
                e = execute(book, o, bar, datetime.fromisoformat(plan["day"] + "T09:35"))
                if o["side"] == "BUY" and e["action"] == "成交":
                    held[c].update(start=block["age"], entry=e["price"], mark=e["price"], sector=o["sector"])
            events.append(e)
    return out


async def opening_tick(root, paper, now):
    from .alpha_daily import get, save

    if now.hour != 9 or not 35 <= now.minute < 40:
        return
    day = now.date().isoformat()
    for path in sorted((root / "alpha-daily").glob("*.json")):
        record = get(path)
        plan = record.get("plan")
        if not plan or plan["day"] != day or plan.get("matched"):
            continue
        codes = {o["code"] for b in plan["accounts"].values() for o in b["orders"]}
        panel = await paper.panel(sorted(codes)) if codes else {}
        bars = {
            c: b
            for c, rows in panel.items()
            for b in rows
            if b.observed_at.astimezone(ZONE).strftime("%Y-%m-%dT%H:%M") == day + "T09:35"
        }
        stamp = datetime.now(ZONE)
        if stamp.date() != now.date() or stamp.hour != 9 or stamp.minute >= 40:
            return
        if len(bars) != len(codes) and stamp.minute < 39:
            continue
        latest = get(path)
        current = latest.get("plan", {})
        if current.get("stamp") != plan.get("stamp") or current.get("matched"):
            continue
        from .alpha_registry import daily_version
        from .opportunity_accounts import transaction,filter_block
        from .research_rights import adjusted
        family=daily_version(record)["id"]
        blocks={k:await adjusted(paper,b,day) for k,b in plan["accounts"].items()}
        if datetime.now(ZONE).strftime("%Y-%m-%dT%H:%M") >= day+"T09:40":
            continue
        with transaction(root) as db:
            effective={};cancelled={}
            for k,b in blocks.items():
                effective[k],cancelled[k]=filter_block(db,family+"/"+k,current.get("stamp"),b)
            settlement=match(dict(plan,accounts=effective),bars)
            for k,r in settlement.items():
                r["orders"].extend(cancelled[k])
            current.update(matched=stamp.isoformat(), settlement=settlement)
            save(path, latest)
