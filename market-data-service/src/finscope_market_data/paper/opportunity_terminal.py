"""Read-only terminal views and typed lifecycle commands for existing account owners."""

from datetime import date, datetime
from statistics import fmean
import json

from .alpha_daily import get, ZONE
from .alpha_registry import snapshot
from .opportunity_accounts import control_state, change, start_release, successor
from .opportunity_study import FILE
from .engine import money
from .performance_ledger import benchmark_levels, forward_fills, ledger_closes
from . import managed_portfolio
from ..forecast.trading_calendar import consecutive_observed_sessions


def display_state(control, curve, first):
    if control in ("STOPPED", "PAUSED", "ARCHIVED"):
        return control
    if curve and curve[-1].get("halted"):
        return "RISK_STOP"
    return "RUNNING" if curve else "OPENED"


def research_accounts(root, accounts):
    controls = control_state(root)
    for a in accounts:
        a["lifecycle"] = display_state(
            controls.get(a["id"], {}).get("state"), a["curve"], a["first"]
        )
        a["release"] = a["strategy"] + "@1"
        if a["lifecycle"] == "OPENED" and any(s.get("matched") for s in a["sessions"]):
            a["lifecycle"] = "RUNNING"
    for family in ("A03", "A06", "A07"):
        v = successor(root, family)
        if not v:
            continue
        book = v["book"]
        id_ = family + "/v2"
        state = display_state(
            controls.get(id_, {}).get("state"), v["curve"], v["first"]
        )
        holding = [
            dict(
                code=c,
                name=p.get("name", c),
                shares=sum(q for _, q in p["lots"]),
                mark=p["mark"],
                cost=p["entry"],
                since=p["lots"][0][0],
                pnl=p["mark"] * sum(q for _, q in p["lots"]) - p["cost"],
            )
            for c, p in book["positions"].items()
        ]
        orderdays = sorted(
            set(v["plans"]) | {o["available"][:10] for o in v["events"] + v["pending"]},
            reverse=True,
        )
        sessions = [
            dict(
                **v["plans"].get(d, {}),
                day=d,
                status="独立模拟",
                orders=[
                    o for o in v["events"] + v["pending"] if o["available"][:10] == d
                ],
                candidates=[],
            )
            for d in orderdays
        ]
        accounts.append(
            dict(
                id=id_,
                family=family,
                strategy=v["release"],
                title=family
                + " V2 · "
                + {"A03": "机会管理", "A06": "回踩确认", "A07": "事件重估"}[family],
                first=v["first"],
                lifecycle=state,
                state=state,
                release=v["release"],
                capital=10000,
                fees=book["fees"],
                fills=book["fills"],
                management="固定规则" if family == "A06" else "AI 管理",
                cash=book["cash"],
                receivable=book.get("dividendReceivable", 0),
                equity=book["cash"]
                + book.get("dividendReceivable", 0)
                + sum(h["shares"] * h["mark"] for h in holding),
                holdings=holding,
                sessions=sessions,
                curve=v["curve"],
                benchmark="沪深 300",
            )
        )
    return accounts


def timeline(account, code, day):
    steps = []
    active = False
    for session in sorted(account["sessions"], key=lambda v: v["day"]):
        if session["day"] > day:
            break
        offered = any(v["code"] == code for v in session["candidates"])
        position = session.get("priorHoldings", {}).get(code)
        trades = [v for v in session["orders"] if v["code"] == code]
        if offered and not active:
            steps.append(
                dict(day=session["day"], stage="信号形成", note="进入该版本当日候选")
            )
        if position:
            steps.append(
                dict(
                    day=session["day"],
                    stage="持仓跟踪",
                    note="盘前持有 " + str(sum(q for _, q in position["lots"])) + " 股",
                )
            )
        for order in trades:
            qty = order.get("quantity")
            stage = (
                order.get("action") or "等待入场"
                if order["side"] == "BUY"
                else order.get("action") or "退出观察"
            )
            note = order.get("reason") or order.get("note", "")
            if qty is not None:
                note = f"{qty} 股 · {note}"
            if order["side"] == "SELL" and order.get("action") == "成交" and position:
                n = sum(q for _, q in position["lots"])
                if n and qty:
                    pnl = qty * (order["price"] - position["cost"] / n) - order["fee"]
                    stage = "退出成交"
                    note += f" · 扣费实现盈亏 {pnl:+.2f} 元"
            steps.append(dict(day=session["day"], stage=stage, note=note))
        if active and not offered and not position and not trades:
            steps.append(
                dict(
                    day=session["day"],
                    stage="机会失效",
                    note="本日未入选，无持仓或委托",
                )
            )
        active = bool(offered or position or trades)
    return steps[-16:]


def opportunity_stage(position, order):
    held = sum(n for _, n in (position or {}).get("lots", []))
    if not order:
        return "持有机会" if held else "新增机会"
    filled = order.get("action") == "成交"
    if order["side"] == "BUY":
        if filled or held:
            return "持有机会"
        return "已结束" if order.get("action") else "等待入场"
    if filled:
        return "持有机会" if held > (order.get("quantity") or 0) else "已结束"
    return "退出观察"


def opportunity(root, day=None):
    study = get(root / FILE, {})
    alpha = snapshot(root)
    accounts = alpha["accounts"]
    archives = {f.stem for f in (root / "opportunity-sessions").glob("*.json")}
    dates = sorted(
        archives | {s["day"] for a in accounts for s in a["sessions"]}, reverse=True
    )
    day = day or next(iter(dates), None)
    frames = get(root / "opportunity-sessions" / (day + ".json"), {}) if day else {}
    rows = []
    for a in accounts:
        s = next((s for s in a["sessions"] if s["day"] == day), {})
        family = a.get("family", a["strategy"])
        frame = frames.get(family, {})
        ideas = {r["code"]: r for r in frame.get("rows", [])}
        # The session's pre-trade book is historical. Never substitute today's holdings into an older plan.
        held = s.get("priorHoldings", {})
        orders = {o["code"]: o for o in s.get("orders", [])}
        candidates = {r["code"]: r for r in s.get("candidates", [])}
        recs = {i["code"]: i for i in (frame.get("decision") or {}).get("ideas", [])}
        v2 = a["id"].endswith("/v2")
        for c in dict.fromkeys([*candidates, *held, *orders, *(ideas if v2 else [])]):
            o = orders.get(c, {})
            h = held.get(c)
            r = candidates.get(c, {})
            stage = opportunity_stage(h, o)
            rows.append(
                dict(
                    account=a["id"],
                    code=c,
                    name=r.get("name")
                    or o.get("name")
                    or ideas.get(c, {}).get("name")
                    or (h or {}).get("name")
                    or c,
                    stage=stage,
                    signal=r.get("signal") or ideas.get(c, {}).get("signal"),
                    holding=h,
                    order=o or None,
                    asOf=s.get("asOf") or frame.get("asOf"),
                    frozen=s.get("frozen"),
                    reason=s.get("reason"),
                    research=ideas.get(c),
                    timeline=timeline(a, c, day),
                    experimental=recs.get(c),
                    budget=s.get("equity"),
                    target=s.get("targets", {}).get(c),
                )
            )
    studies = [
        {k: v for k, v in r.items() if k != "results"}
        | {"outcome": r["results"].get("open/2")}
        for r in study.get("rows", [])
    ]
    v1 = next((v["history"] for v in alpha["versions"] if v["id"] == "A06"), [])
    events = get(root / "alpha-event-population.json", {})
    economic = get(root / "event-economic-cases.json", {})
    cases = economic.get("items", [])
    comp = get(root / "reversal-comparison.json", {})
    return dict(
        exitComparison=comp.get("exits", []),
        comparison=[
            {k: v for k, v in b.items() if k != "curve"}
            for b in comp.get("batches", [])
        ],
        sessionResearch=get(root / "alpha-session-research.json", {}),
        economicSummary=dict(
            reports=economic.get("publications", 0),
            revisedAnnual=sum(
                any(
                    u["impact"]["annualImpact"] is not None
                    for u in r.get("updates", [])
                )
                for r in cases
                if r["impact"]["annualImpact"] is None
            ),
            groups=len(cases),
            projected=sum(r["impact"]["projectedProfit"] is not None for r in cases),
            annual=sum(r["impact"]["annualImpact"] is not None for r in cases),
        ),
        eventGroups=events.get("cohorts", []),
        eventCount=len(events.get("items", [])),
        eventLesson=get(root / "alpha-event-population-lesson.json"),
        day=day,
        dates=dates,
        rows=rows,
        frames=frames,
        reference=[v for v in v1 if v["capital"] == 10000],
        history={
            k: study.get(k)
            for k in ("start", "split", "end", "metrics", "events", "attribution")
        },
        reversal=studies,
        lesson=get(root / "alpha-event-lesson-v2.json"),
        accounts=[dict(id=a["id"], title=a["title"]) for a in accounts],
    )


def leaderboard(lab, start=None, end=None):
    root = lab.path.parent
    alpha = snapshot(root)
    entries = []
    for a in alpha["accounts"]:
        pts = {
            r["day"]: dict(
                eq=a["capital"] * (1 + r["net"]),
                weight=r.get("weight"),
                fees=r.get("fees"),
                invalid=bool(r.get("stale") or r.get("rights")),
            )
            for r in a["curve"]
        }
        entries.append(
            (a["id"], a["title"], a["lifecycle"], a["capital"], pts, a["release"])
        )
    with lab.db() as db:
        db.execute("BEGIN")
        for version, title, cap, state in db.execute("""
            SELECT a.id,json_extract(v.spec,'$.rule.name'),json_extract(v.spec,'$.capital'),a.lifecycle
            FROM paper_account a JOIN paper_version v USING(id)"""):
            records = db.execute("""
                SELECT point FROM paper_point WHERE id=? AND substr(at,12,5)='15:00' ORDER BY at""",
                (version,))
            closes = ledger_closes(json.loads(s) for (s,) in records)
            pts = {}
            for d, p in closes.items():
                eq = p["equity"]
                cash = p.get("cash")
                weight = (eq - cash - p.get("receivable", 0)) / eq if eq and cash is not None else None
                pts[d] = dict(at=p["at"], eq=eq, weight=weight, invalid=bool(p.get("stale") or p.get("unverifiedActions")))
            entries.append((f"paper/{version}", title, state, cap, pts, f"#{version}"))
        for id_, definition, state in db.execute(
            "SELECT p.id,p.definition,a.lifecycle FROM portfolio_policy p JOIN portfolio_account a USING(id)"
        ):
            spec = json.loads(definition)
            pts = {}
            for (raw,) in db.execute(
                "SELECT point FROM portfolio_close WHERE id=? ORDER BY at", (id_,)
            ):
                p = json.loads(raw)
                pts[p["day"]] = dict(
                    eq=p["equity"],
                    fees=p["fees"],
                    invalid=bool(p.get("stale")),
                    weight=sum(p["closingWeights"].values()),
                )
            entries.append(
                (
                    "portfolio/" + str(id_),
                    spec.get("name", "组合 " + str(id_)),
                    state,
                    spec["policy"]["capital"],
                    pts,
                    "组合 #" + str(id_),
                )
            )
        dates = sorted({d for _, _, _, _, pts, _ in entries for d in pts})
        end = end or (dates[-1] if dates else None)
        through = [d for d in dates if d <= end]
        # Five close-to-close returns require six valuations.
        start = start or (through[-6:][0] if through else None)
        days = [d for d in through if d >= start]
        fees = {}
        for key, _, _, _, pts, _ in entries:
            if len(days) < 2 or start not in pts or end not in pts:
                continue
            if key.startswith("paper/"):
                fills = forward_fills(db, int(key.split("/")[1]), pts[start]["at"], pts[end]["at"])
                if fills is not None and all(e.get("fee") is not None for e in fills):
                    fees[key] = money(sum(e["fee"] for e in fills))
            elif pts[end]["fees"] is not None and pts[start]["fees"] is not None:
                fees[key] = money(pts[end]["fees"] - pts[start]["fees"])
    levels = benchmark_levels(lab.index_store, days, 10000) if len(days) >= 2 else {}
    benchmark = levels[end] / levels[start] - 1 if start in levels and end in levels else None
    gap = any(not consecutive_observed_sessions(date.fromisoformat(a), date.fromisoformat(b))
              for a, b in zip(days, days[1:]))
    rows = []
    for key, title, state, cap, pts, release in entries:
        available = sorted(d for d in pts if d <= end)
        last = available[-1] if available else None
        r = dict(id=key, title=title, state=state, release=release, days=len(available),
                 start=next(iter(available), None), last=last,
                 since=pts[last]["eq"] / cap - 1 if last and cap and not pts[last]["invalid"] else None)
        reason = ""
        missing = [d for d in days if d not in pts]
        suspect = [d for d in days if d in pts and pts[d]["invalid"]]
        if len(days) < 2:
            reason = "至少需要两个收盘日"
        elif gap:
            reason = "共同区间有交易日缺口"
        elif missing:
            reason = f"缺少 {missing[0]} 收盘估值" if len(missing) == 1 else f"缺 {len(missing)} 个收盘日，首个为 {missing[0]}"
        elif start not in pts or end not in pts:
            reason = "缺少区间端点的收盘估值"
        elif suspect:
            reason = f"{suspect[0]} 行情或公司行为待核对"
        elif pts[start]["eq"] <= 0:
            reason = "期初收盘权益须为正数"
        else:
            opening = pts[start]["eq"]
            net = pts[end]["eq"] / opening - 1
            peak = opening
            dd = 0
            for d in days:
                peak = max(peak, pts[d]["eq"])
                dd = max(dd, 1 - pts[d]["eq"] / peak)
            weights = [pts[d]["weight"] for d in days[1:]]
            fee = fees.get(key)
            rate = fee / opening if fee is not None else None
            r.update(
                net=net,
                excess=net - benchmark if benchmark is not None else None,
                dd=dd, fees=fee, feeRate=rate,
                beforeFees=(pts[end]["eq"] - opening + fee) / opening if fee is not None else None,
                weight=fmean(weights) if all(w is not None for w in weights) else None,
                equity=[pts[d]["eq"] for d in days],
            )
            if benchmark is None:
                reason = "区间基准不完整"
        if reason and not gap and (missing or suspect) and end in pts:
            # Offer a shorter window only on request. Never rank different spans together.
            cutoff = max(missing + suspect)
            r["resumeFrom"] = next((d for d in days if cutoff < d < end and pts[d]["eq"] > 0), None)
        rows.append(dict(**r, reason=reason))
    return dict(
        start=start, end=end, dates=dates, days=days, benchmark=benchmark,
        rows=sorted(rows, key=lambda r: (bool(r["reason"]), -(r.get("excess") or 0), r["id"])),
    )


def control(lab, account, action):
    if not account or "/" not in account:
        raise ValueError("需要有效的账户编号")
    family, key = account.split("/", 1)
    now = datetime.now(ZONE)
    root = lab.path.parent
    if (
        action in ("SUCCESSOR", "SWITCH")
        and family in ("A03", "A06", "A07")
        and key in ("fixed", "managed", "event", "rev2")
    ):
        if not any(a["id"] == account for a in snapshot(root)["accounts"]):
            raise ValueError("原账户不存在")
        return start_release(
            root, family, now, replace_account=account if action == "SWITCH" else None
        )
    if action not in ("RUNNING", "STOPPED", "PAUSED"):
        raise ValueError("此账户不支持该版本或操作")
    if family == "paper" and key.isdigit():
        return lab.transition(int(key), action)
    if family == "portfolio" and key.isdigit():
        return managed_portfolio.control(
            lab,
            int(key),
            {"RUNNING": "start", "STOPPED": "stop", "PAUSED": "pause"}[action],
            now,
        )
    if not any(a["id"] == account for a in snapshot(root)["accounts"]):
        raise ValueError("找不到账户")
    change(root, account, action, now)
    return dict(id=account, state=action)


def event_page(root, page, kind, search, economic=False):
    file = "event-economic-cases.json" if economic else "alpha-event-population.json"
    source = get(root / file, {}).get("items", [])
    query = (search or "").strip()
    rows = [
        r
        for r in reversed(source)
        if (not kind or r["kind"] == kind)
        and (
            not query
            or any(query in str(s.get("title") or "") for s in r.get("reports", []))
            or any(
                query in str(r.get(k) or "") for k in ("name", "code", "title", "day")
            )
        )
    ]
    return dict(page=page, total=len(rows), items=rows[(page - 1) * 12 : page * 12])
