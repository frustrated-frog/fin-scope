"""Prospective, isolated V2 execution. Decisions cannot fill a bar which had already started."""

import asyncio
from copy import deepcopy
from datetime import datetime, timedelta
import json
import logging

from ..forecast.trading_calendar import next_session, previous_session
from .alpha_daily import get, ZONE
from .alpha_forward_prices import equity_closes
from .opportunity_accounts import successor, transaction, blocked
from .opportunity_decisions import dossiers
from .opportunity_study import FILE
from .releases import entry_v2
from .releases.manifest import verify, verify_v2
from .engine import execute, sellable_shares
from .research_rights import refresh, unresolved
from .performance_ledger import benchmark_levels

FAMILIES = ("A03", "A06", "A07")


def nav(book):
    return (
        book["cash"]
        + book.get("dividendReceivable", 0)
        + sum(
            p["mark"] * sum(q for _, q in p["lots"]) for p in book["positions"].values()
        )
    )


def record(root, family, state):
    rev = state["revision"]
    ledger = {
        k: v for k, v in state.items() if k not in ("release", "first", "revision")
    }
    with transaction(root) as db:
        if (
            db.execute(
                "UPDATE opportunity_successor SET ledger=?,revision=revision+1 WHERE family=? AND revision=?",
                (json.dumps(ledger, allow_nan=False, ensure_ascii=False), family, rev),
            ).rowcount
            != 1
        ):
            raise ValueError("账本已更新，请重读")
    state["revision"] += 1


def simulate_bar(
    family,
    state,
    frame,
    series,
    now,
    disabled,
    *,
    allow_entries=True,
    exit_rule=entry_v2.exit_reason,
):
    book = state["book"]
    day = now.date().isoformat()
    clock = now.replace(tzinfo=None)
    stamp = clock.isoformat(timespec="seconds")
    pending = state["pending"]
    events = state["events"]
    positions = book["positions"]
    rows = {r["code"]: r for r in frame["rows"]}
    recommendations = {
        r["code"]: r for r in (frame.get("decision") or {}).get("ideas", [])
    }
    state.setdefault("plans", {}).setdefault(
        day,
        dict(
            priorHoldings=deepcopy(positions),
            asOf=frame["asOf"],
            frozen=frame["created"],
        ),
    )
    observed = {}
    for code, seq in series.items():
        recent = [
            (b.observed_at.astimezone(ZONE).replace(tzinfo=None), b)
            for b in seq
            if b.observed_at.astimezone(ZONE).date() == now.date()
            and b.observed_at.astimezone(ZONE) <= now
            and not getattr(b, "estimated_volume", False)
            and b.volume > 0
        ]
        if recent and 0 <= (clock - recent[-1][0]).total_seconds() < 300:
            observed[code] = recent
    if disabled:
        events.extend(
            dict(o, action="未成交", reason=disabled, at=stamp) for o in pending
        )
        pending.clear()
        return
    exits = state.setdefault("riskExits", {})
    for o in sorted(pending[:], key=lambda x: x["side"] == "BUY"):
        c = o["code"]
        if o["side"] == "BUY" and (
            not allow_entries
            or c in exits
            or state.get("riskHalt")
            or (
                family in ("A03", "A07")
                and recommendations.get(c, {}).get("action") != "入场"
            )
            or (
                family == "A07"
                and any(
                    e["kind"] in ("重大不利", "催化撤销")
                    for e in rows.get(c, {}).get("events", [])
                )
            )
        ):
            events.append(
                dict(
                    o,
                    at=stamp,
                    action="未成交",
                    reason="最新事件、风控或投资决定已撤回买单",
                )
            )
            pending.remove(o)
            continue
        seq = observed.get(c, [])
        due = datetime.fromisoformat(o["available"])
        if (
            seq
            and due <= seq[-1][0] - timedelta(minutes=5)
            and seq[-1][0] - due <= timedelta(minutes=10)
        ):
            at, bar = seq[-1]
            old = positions.get(c)
            if o["side"] == "BUY" and (
                (old is None and len(positions) >= 3)
                or any(
                    k != c and p["sector"] == o["sector"] for k, p in positions.items()
                )
            ):
                result = dict(o, action="未成交", reason="名额或行业限制")
            else:
                result = execute(book, o, bar, at)
            if result["action"] == "成交" and c in positions:
                p = positions[c]
                p.update(
                    name=o["name"],
                    sector=o["sector"],
                    start=(old or {}).get("start", len(state["curve"])),
                    entry=p["cost"] / sum(q for _, q in p["lots"]),
                    mark=bar.close,
                )
            events.append(dict(result, at=at.isoformat()))
            pending.remove(o)
        elif clock - due > timedelta(minutes=10):
            events.append(
                dict(o, action="未成交", reason="错过行情窗口，不补单", at=stamp)
            )
            pending.remove(o)
    touched = {o["code"] for o in [*pending, *events] if o["available"][:10] == day}
    for c in [*positions, *[k for k in rows if k not in positions]]:
        if c not in observed:
            continue
        seq = observed[c]
        at, b = seq[-1]
        p = positions.get(c)
        if not p and (c in touched or not allow_entries):
            continue
        r = rows.get(c, {})
        decision = recommendations.get(c, {})
        n = sum(q for _, q in p["lots"]) if p else 0
        if p:
            p["mark"] = b.close
        age = len(state["curve"]) - (p["start"] if p else 0)
        exit_note = (
            exit_rule(
                family,
                age,
                b.close / p["entry"] - 1,
                invalid=any(
                    e["kind"] in ("重大不利", "催化撤销") for e in r.get("events", [])
                ),
            )
            if p
            else None
        )
        if p and (
            state.get("riskHalt") or exit_note or decision.get("action") == "退出"
        ):
            exits.setdefault(c, exit_note or decision.get("reason") or "组合回撤风控")
        forced = p and c in exits
        if forced:
            side, qty, reason = "SELL", sellable_shares(p, day), exits[c]
            if any(o["code"] == c and o["side"] == "SELL" for o in pending):
                continue
            if at.isoformat() <= state.setdefault("lastRiskBar", {}).get(c, ""):
                continue
            state["lastRiskBar"][c] = at.isoformat()
        elif c in touched or at.isoformat() <= state.setdefault("lastSignal", {}).get(
            c, ""
        ):
            continue
        elif p and decision.get("action") == "减仓":
            side = "SELL"
            qty = max(
                0,
                n - int(nav(book) * decision["weight"] / b.close / r["lot"]) * r["lot"],
            )
            reason = decision["reason"]
        else:
            if (
                p
                or not allow_entries
                or not r.get("eligibleForEntry", True)
                or not r.get("price")
                or state.get("riskHalt")
                or (family != "A06" and decision.get("action") != "入场")
            ):
                continue
            if family == "A06" and (clock.hour >= 11 or r["score"] <= 0):
                continue
            trigger = next(
                (
                    e["at"]
                    for e in reversed(r.get("events", []))
                    if e["kind"]
                    in ("合同订单", "监管批准", "财报披露", "产业政策", "供需变化")
                ),
                None,
            )
            bars = [
                (
                    t.isoformat(),
                    {k: getattr(z, k) for k in ("open", "high", "low", "close")},
                )
                for t, z in seq
                if not trigger or t.isoformat() > trigger
            ]
            if family == "A07" and not trigger:
                continue
            if family == "A07" and any(
                e["kind"] in ("重大不利", "催化撤销") for e in r.get("events", [])
            ):
                continue
            if not entry_v2.entry(
                {"A06": "pullback", "A07": "event", "A03": "confirmation"}[family],
                r["price"],
                bars,
                at.isoformat(),
                trigger if family == "A07" else None,
            ):
                continue
            weight = decision.get("weight", 1 / 3)
            qty = int((nav(book) * weight - 5) / b.close / r["lot"]) * r["lot"]
            side = "BUY"
            reason = decision.get("reason", "反转综合排序及盘中回踩确认")
        if not forced:
            state.setdefault("lastSignal", {})[c] = at.isoformat()
        if qty <= 0:
            continue
        o = dict(
            code=c,
            name=r.get("name", (p or {}).get("name", c)),
            sector=r.get("sector", (p or {}).get("sector", "未知")),
            side=side,
            available=stamp,
            note=reason,
            maxShares=qty,
            budget=nav(book) * (decision.get("weight") or 1 / 3),
        )
        pending.append(o)
    for c in list(exits):
        if c not in positions:
            del exits[c]


async def tick(root, paper, family, now, *, allow_entries=True):

    state = successor(root, family)
    if not state or state["first"] > now.date().isoformat():
        return
    if state.get("digest") != verify_v2():
        raise ValueError("账户绑定的版本摘要不一致")
    day = now.date().isoformat()
    frame = get(root / "opportunity-sessions" / (day + ".json"), {}).get(family)
    if not frame or datetime.fromisoformat(frame["created"]) >= now:
        if not state["book"]["positions"] and not state["pending"]:
            return
        frame = dict(rows=[], asOf=day, created=now.isoformat())
        allow_entries = False
    frame = deepcopy(frame)
    frame["rows"].sort(key=lambda x: (-x["score"], x["code"]))
    candidates = (
        frame["rows"][:12]
        if family == "A06"
        else [
            r
            for r in frame["rows"]
            if r["code"]
            in {
                i["code"]
                for i in (frame.get("decision") or {}).get("ideas", [])
                if i["action"] != "等待"
            }
        ]
    )
    codes = list(
        dict.fromkeys(
            [
                *state["book"]["positions"],
                *[o["code"] for o in state["pending"]],
                *[r["code"] for r in candidates if allow_entries],
            ]
        )
    )
    if not codes:
        return
    bars = await paper.panel(codes)
    now = datetime.now(ZONE)
    if now.date().isoformat() != day:
        return
    await refresh(paper, state["book"], day)
    # Lock lifecycle and ledger commit together. A pause between fetching bars and matching takes effect.
    with transaction(root) as db:
        disabled = blocked(db, family + "/v2", frame["created"])
        simulate_bar(
            family,
            state,
            frame,
            bars,
            datetime.now(ZONE),
            disabled,
            allow_entries=allow_entries,
        )
        payload = {
            k: v for k, v in state.items() if k not in ("revision", "first", "release")
        }
        db.execute(
            "UPDATE opportunity_successor SET ledger=?,revision=revision+1 WHERE family=? AND revision=?",
            (
                json.dumps(payload, allow_nan=False, ensure_ascii=False),
                family,
                state["revision"],
            ),
        )


async def mark(root, paper, family, day):
    state = successor(root, family)
    if (
        not state
        or day < state["first"]
        or any(r["day"] == day for r in state["curve"])
    ):
        return
    if state.get("digest") != verify_v2():
        raise ValueError("账户绑定的版本摘要不一致")
    book = state["book"]
    await refresh(paper, book, day)
    raw = await asyncio.to_thread(equity_closes, root, day) if book["positions"] else {}
    stale = []
    for c, p in book["positions"].items():
        if c in raw:
            p["mark"] = raw[c].close
        else:
            stale.append(c)
    base = str(previous_session(datetime.fromisoformat(state["first"]).date()))
    levels = benchmark_levels(paper.index_store, [base, day], 10000)
    eq = nav(book)
    peak = max([10000] + [10000 * (1 + r["net"]) for r in state["curve"]])
    state["riskHalt"] = bool(state.get("riskHalt") or eq <= 0.9 * peak)
    state["curve"].append(
        dict(
            day=day,
            net=eq / 10000 - 1,
            index=levels[day] / 10000 - 1 if day in levels else None,
            stale=stale,
            halted=state["riskHalt"],
            rights=unresolved(book),
            fees=book["fees"],
            weight=(eq - book["cash"] - book.get("dividendReceivable", 0)) / eq
            if eq
            else None,
        )
    )
    record(root, family, state)


async def maintain(root, paper, stop):
    from .opportunity_intraday import scan

    loop = asyncio.get_running_loop()

    def quotes(codes):
        task = asyncio.run_coroutine_threadsafe(paper.panel(codes), loop)
        try:
            return task.result(timeout=25)
        except TimeoutError:
            task.cancel()
            return {}

    attempted = {}
    last_scan = None
    scan_task = None
    scan_ok = False
    while not stop.is_set():
        now = datetime.now(ZONE)
        today = now.date()
        day = str(today)
        try:
            if get(root / FILE):
                verify()
                due = next_session(
                    previous_session(today + timedelta(days=int(now.hour >= 16)))
                )
                # Retry incomplete research only before opening. Never synthesize a missed morning plan.
                if due and (due > today or (now.hour, now.minute) < (9, 30)):
                    date_key = str(due)
                    last, attempts = attempted.get(date_key, (0, 0))
                    if last + 600 < now.timestamp():
                        frozen = get(
                            root / "opportunity-sessions" / (date_key + ".json"), {}
                        )
                        if (
                            any(k not in frozen for k in FAMILIES)
                            or any(
                                x.get("inputVersion", 0) < (5 if k == "A07" else 4)
                                for k, x in frozen.items()
                            )
                            or (
                                attempts < 3
                                and any(x.get("modelError") for x in frozen.values())
                            )
                        ):
                            attempted[date_key] = (
                                now.timestamp(),
                                attempts + int(bool(frozen)),
                            )
                            await asyncio.to_thread(dossiers, root, date_key)
                if (
                    now.hour >= 16
                    and str(previous_session(today + timedelta(days=1))) == day
                ):
                    for family in FAMILIES:
                        try:
                            await mark(root, paper, family, day)
                        except Exception as e:
                            logging.getLogger(__name__).warning(
                                "%s 日终估值等待重试 %s", family, type(e).__name__
                            )
                if (
                    (9, 35) <= (now.hour, now.minute) <= (15, 0)
                    and not (11, 30) < (now.hour, now.minute) < (13, 5)
                    and due == today
                ):
                    slot = now.strftime("%Y-%m-%dT%H:") + str(now.minute // 5)
                    if scan_task and scan_task.done():
                        finished, scan_task = scan_task, None
                        try:
                            finished.result()
                            scan_ok = True
                        except Exception as e:
                            scan_ok = False
                            logging.getLogger(__name__).warning(
                                "盘中事件更新失败，暂停事件入场 %s", type(e).__name__
                            )
                    if slot != last_scan and scan_task is None:
                        last_scan = slot
                        scan_task = asyncio.create_task(
                            asyncio.to_thread(scan, root, now, quotes)
                        )
                    for family in FAMILIES:
                        try:
                            await tick(
                                root,
                                paper,
                                family,
                                now,
                                allow_entries=family != "A07"
                                or (scan_task is None and scan_ok),
                            )
                        except Exception as e:
                            logging.getLogger(__name__).warning(
                                "%s 独立撮合等待重试 %s", family, type(e).__name__
                            )
        except Exception as e:
            logging.getLogger(__name__).warning(
                "独立研究版本等待重试 %s", type(e).__name__
            )
        try:
            await asyncio.wait_for(stop.wait(), 20 if 9 <= now.hour <= 15 else 90)
        except asyncio.TimeoutError:
            pass
