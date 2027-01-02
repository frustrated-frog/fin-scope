"""Maintain frozen formula accounts. New research is scheduled only via daily_python."""

import asyncio
from datetime import datetime, timedelta
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from os import replace
from zoneinfo import ZoneInfo

from .alpha_trials import Panel, baseline, read, lot, replay, END

ZONE = ZoneInfo("Asia/Shanghai")


def accounts(root):
    out = []
    with read(root, "paper-trading.db") as db:
        db.execute("BEGIN")
        for num, raw, cap in db.execute("""SELECT id,book,json_extract(spec,'$.capital') FROM paper_account
                                          JOIN paper_version USING(id) WHERE id IN (1,2)"""):
            book = json.loads(raw)
            last = db.execute(
                "select point from paper_point where id=? order by at desc limit 1", (num,)
            ).fetchone()
            if not last or not cap:
                continue
            p = json.loads(last[0])
            traded = {
                c
                for (c,) in db.execute(
                    """select distinct json_extract(e.value,'$.code') from paper_point p,
               json_each(p.point,'$.events') e where p.id=? and json_extract(e.value,'$.action')='成交'""",
                    (num,),
                )
            }
            rejected = {}
            for code, reason, n in db.execute(
                """SELECT json_extract(e.value,'$.code'),json_extract(e.value,'$.reason'),count(*)
                 FROM paper_point p,json_each(p.point,'$.events') e WHERE p.id=? AND json_extract(e.value,'$.action')='未成交'
                 AND json_extract(e.value,'$.side')='BUY' GROUP BY 1,2""",
                (num,),
            ):
                rejected.setdefault(code, []).append(f"{reason} ×{n}")
            stocks = [
                dict(
                    code=c,
                    net=book["marks"][c] / a - 1,
                    min=round(a * lot(c) + 5, 2),
                    held=c in traded,
                    rejected=rejected.get(c, []),
                )
                for c, a in book["anchors"].items()
                if a and c in book["marks"]
            ]
            out.append(
                dict(
                    id=num,
                    at=p["at"],
                    capital=cap,
                    net=p["equity"] / cap - 1,
                    pool=p["benchmark"] / cap - 1,
                    fees=book["fees"],
                    fills=book["fills"],
                    stocks=sorted(stocks, key=lambda r: -r["net"]),
                )
            )
    return out


def save(path, value):
    content = json.dumps(value, ensure_ascii=False, allow_nan=False)
    with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as tmp:
        tmp.write(content)
    replace(tmp.name, path)


def get(path, otherwise=None):
    return json.loads(path.read_bytes()) if path.exists() else otherwise


def advance_archive(root, panel):
    for path in sorted((root / "alpha-daily").glob("*.json")):
        record = get(path)
        if not record.get("enabled"):
            continue
        prior = record["results"].get("前向模拟", [])
        cutoff = prior[0]["curve"][-1]["day"] if prior else record["enabled"]
        days = [d for d in panel.groups if d > cutoff]
        if not days:
            continue
        if min(panel.cover[d][0] for d in days) < 30:
            raise ValueError("前向行情不足")
        plan = record.get("plan", {})
        settlements = {plan["day"]: plan["settlement"]} if plan.get("matched") else {}
        record.setdefault("missed", []).extend(d for d in days if d not in settlements)
        from .alpha_tape import RawTape

        marks = RawTape(root, days[0], days[-1]) if record.get("executionMethod") == "RAW_FIRST_5M" else None
        record["results"]["前向模拟"] = [
            replay(
                panel,
                days,
                k,
                10000,
                record["spec"] if k == "ai" else None,
                prior[i] if prior else None,
                settlements=settlements,
                raw_tape=marks,
            )
            for i, k in enumerate(("ai", "hold"))
        ]
        latest = get(path)
        if latest.get("plan", {}).get("stamp") == plan.get("stamp") and latest.get("plan", {}).get("matched"):
            record["plan"] = latest["plan"]
        save(path, record)


def settle_archive(root, today, end):
    panel = Panel(root, end)
    if not panel.days or panel.days[-1] != end:
        raise ValueError("沪深 300 收盘记录未更新")
    if not (root / "alpha-baseline.json").exists():
        save(root / "alpha-baseline.json", baseline(panel))
    advance_archive(root, panel)
    from .alpha_open import plan_next

    active = {path: r for path in (root / "alpha-daily").glob("*.json") if (r := get(path)).get("enabled")}
    if active:
        previous_plans = {path: r.get("plan", {}).get("stamp") for path, r in active.items()}
        plan_next(root, panel, list(active.values()))
        for path, r in active.items():
            plan = r.get("plan", {})
            if (
                plan.get("stamp") != previous_plans[path]
                and datetime.now(ZONE).isoformat() < plan["day"] + "T09:30"
            ):
                save(path, r)
        if panel.days[-1] > end:
            del panel.groups[panel.days.pop()]
    save(root / "alpha-status.json", dict(date=today, end=end, state="已完成", scope="ARCHIVE"))


def snapshot(root, date=None):
    from .alpha_feedback import account_feedback
    from .daily_python import latest_batch

    current_accounts = accounts(root)
    with read(root, "paper-trading.db") as db:
        batch = latest_batch(db)
    paths = sorted((root / "alpha-daily").glob("*.json"), reverse=True)
    return dict(
        latestBatch=batch,
        status={**get(root / "alpha-status.json", {}), "scope": "ARCHIVE"},
        baseline=get(root / "alpha-baseline.json"),
        revised=get(root / "alpha-revised.json"),
        quality=get(root / "alpha-quality.json"),
        pair=get(root / "a03-research-pair.json"),
        mechanisms=get(root / "alpha-mechanisms.json"),
        dates=[p.stem for p in paths],
        active=[p.stem for p in paths if get(p).get("enabled")],
        daily=next((get(p) for p in paths if date is None or p.stem == date), None),
        accounts=current_accounts,
        feedback=account_feedback(root, current_accounts),
    )


async def maintain(root, router, stop, paper):
    from . import daily_python

    await asyncio.gather(daily_python.maintain(paper.jobs, stop), _daily_worker(Path(root), router, stop),
                         _opening_worker(Path(root), paper, stop))


async def _opening_worker(root, paper, stop):
    from .alpha_open import opening_tick
    import logging

    while not stop.is_set():
        now = datetime.now(ZONE)
        if now.hour == 9 and 35 <= now.minute < 40:
            try:
                await opening_tick(root, paper, now)
            except Exception as exc:
                logging.getLogger(__name__).warning("Alpha opening unavailable: %s", type(exc).__name__)
        try:
            await asyncio.wait_for(stop.wait(), 10 if now.hour == 9 else 120)
        except asyncio.TimeoutError:
            pass


async def _daily_worker(root, router, stop):
    from ..forecast.trading_calendar import previous_session
    from ..models import StockSymbol, DataCapability
    import logging

    root = Path(root)
    while not stop.is_set():
        now = datetime.now(ZONE)
        day = now.date().isoformat()
        delay = 20 if now.hour == 9 else 180
        if now.hour == 9 and 20 <= now.minute < 41:
            try:
                await asyncio.wait_for(stop.wait(), 20)
            except asyncio.TimeoutError:
                pass
            continue
        try:
            status = get(root / "alpha-status.json", {})
            if now.hour >= 8 and day > END and (root / "quant/industry-membership-history.json").exists():
                cutoff = previous_session(now.date() + timedelta(days=int(now.hour >= 21)))
                if cutoff is None:
                    raise ValueError("交易日历未覆盖当前日期")
                end = str(cutoff)
                if (status.get("date"), status.get("end"), status.get("state")) != (day, end, "已完成"):
                    save(root / "alpha-status.json", dict(date=day, end=end, state="计算中"))
                    await router.fetch(
                        DataCapability.DAILY_BARS,
                        StockSymbol(market="SH", code="000300"),
                        limit=850,
                        require_adjusted=True,
                        force_refresh=True,
                    )
                    await asyncio.to_thread(settle_archive, root, day, end)
        except Exception as exc:
            logging.getLogger(__name__).warning("Archived account settlement failed: %s", type(exc).__name__)
            detail = str(exc) if type(exc) in (ValueError, RuntimeError) else type(exc).__name__
            save(root / "alpha-status.json", dict(date=day, state="一小时后重试 · " + detail[:120]))
            delay = (
                min(3600, max(30, (9 * 60 + 20 - now.hour * 60 - now.minute) * 60))
                if now.hour < 9 or (now.hour == 9 and now.minute < 20)
                else 3600
            )
        try:
            await asyncio.wait_for(stop.wait(), delay)
        except asyncio.TimeoutError:
            pass
