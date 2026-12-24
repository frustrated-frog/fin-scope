"""Reproducible research priorities for frozen full-market pairs. Never mutate accounts."""

import json
from datetime import date, datetime, time, timedelta
from enum import StrEnum
from itertools import pairwise

from ..forecast.trading_calendar import consecutive_observed_sessions, previous_session
from . import cross_rights, forward_attribution, performance_ledger, recent_pair
from .cross_enrollment import finite
from .engine import SHANGHAI, money

BLOCK = 10
WINDOW = 2 * BLOCK
GUIDE = """
forwardReview 只评价冻结后共同结算的模拟交易。最近 20 日拆成相邻两段，每段 10 日。
PRIORITY 优先复验，REVIEW 优先排查，WATCH 继续观察，INCOMPLETE 先核资料。
比较扣费收益、回撤幅度、成交与持仓差异。过窗未成是执行问题，不能当作策略增益。
这只是研发排序，不改变账户，不代表统计显著。相邻日期复用窗口，不能累加证据。
"""


class Verdict(StrEnum):
    PRIORITY = "PRIORITY"
    REVIEW = "REVIEW"
    WATCH = "WATCH"
    INCOMPLETE = "INCOMPLETE"


def valid_close(point):
    marks = point.get("positionValues")
    holdings = point.get("holdings")
    if (
        point.get("stale")
        or point.get("unresolvedActions")
        or not isinstance(marks, dict)
        or not isinstance(holdings, dict)
        or marks.keys() != holdings.keys()
        or any(type(q) is not int or q <= 0 for q in holdings.values())
        or not all(finite(v) and v > 0 for v in marks.values())
        or not all(finite(point.get(k)) for k in ("equity", "cash", "receivable"))
        or point["equity"] <= 0
    ):
        return False
    return abs(money(point["equity"] - point["cash"] - point["receivable"] - sum(marks.values()))) <= 0.01


def load_leg(db, job, family, version, cutoff, window=WINDOW, *, from_start=False):
    key, capital = version["id"], version["capital"]
    fingerprint = f"cross-section:{job}:{family}:{capital}" + (":control" if version["control"] else "")
    row = db.execute(
        """SELECT a.started,v.created,json_extract(v.spec,'$.capital')
        FROM paper_account a JOIN paper_version v ON v.id=a.id WHERE a.id=? AND v.fingerprint=?""",
        (key, fingerprint),
    ).fetchone()
    if not row or not row[0] or row[0] < row[1] or row[2] != capital:
        raise ValueError("账户、冻结版本或本金不匹配")
    started = row[0]
    rows = db.execute(
        """SELECT at,point FROM paper_point WHERE id=? AND at>? AND at<=?
        AND substr(at,12,5)='15:00' ORDER BY at """ + ("ASC" if from_start else "DESC") + " LIMIT ?",
        (key, started, cutoff.isoformat(), window + 1),
    )
    closes = []
    for at, raw in rows:
        point = json.loads(raw)
        if point.get("at") != at:
            raise ValueError("收盘记录时点不一致")
        closes.append(point)
    if not from_start:
        closes.reverse()
    cross_rights.reconcile(db, key, closes, cutoff=cutoff)
    return started, closes


def executions(db, key, after, closes, holdings, *, include_time=False):
    daily = {p["at"][:10]: [] for p in closes}
    rows = db.execute(
        """SELECT at,json_extract(point,'$.events') FROM paper_point
        WHERE id=? AND at>? AND at<=? ORDER BY at""",
        (key, after, closes[-1]["at"]),
    )
    for at, raw in rows:
        if not raw or at[:10] not in daily:
            raise ValueError("缺少成交明细或成交日没有收盘记录")
        events = json.loads(raw)
        if not isinstance(events, list):
            raise TypeError("成交明细格式不完整")
        for event in events:
            if event.get("action") not in ("成交", "未成交"):
                raise ValueError("未知成交状态")
            if event.get("action") == "成交" and (
                not forward_attribution.has_execution_terms(event)
                or not finite(event.get("fee"))
                or event["fee"] < 0
            ):
                raise ValueError("缺少成交价格、数量或税费")
            # Audits compare each event with its frozen payload. Only the review needs the enclosing clock.
            daily[at[:10]].append({**event, "at": at} if include_time else event)
    quantities = dict(holdings)
    for day, close in zip(daily.values(), closes, strict=True):
        for event in day:
            if event["action"] == "成交":
                code = event["code"]
                quantity = event["quantity"] if event["side"] == "BUY" else -event["quantity"]
                quantities[code] = quantities.get(code, 0) + quantity
                if quantities[code] == 0:
                    del quantities[code]
        if quantities != close["holdings"]:
            raise ValueError("成交股数与收盘持仓不一致，需核对交易或权益")
    return list(daily.values())


def metrics(closes, events, opening):
    peak, drawdown = opening, 0.0
    for p in closes:
        peak = max(peak, p["equity"])
        drawdown = max(drawdown, 1 - p["equity"] / peak)
    orders = [e for day in events for e in day]
    fills = [e for e in orders if e["action"] == "成交"]
    pnl = money(closes[-1]["equity"] - opening)
    return {
        "opening": opening,
        "pnl": pnl,
        "net": pnl / opening,
        "drawdown": drawdown,
        "fills": len(fills),
        "fees": money(sum(e["fee"] for e in fills)),
        "turnover": money(sum(money(e["price"] * e["quantity"]) for e in fills)) / opening,
        "unfilled": sum(e["action"] == "未成交" or e.get("fillStatus") == "PARTIAL" for e in orders),
        "expired": sum(e.get("reason") == "开盘撮合窗口已过" for e in orders),
    }


def trades(events):
    return sorted(
        (e["code"], e["side"], e["quantity"], e["price"], e["fee"]) for e in events if e["action"] == "成交"
    )


def segment(legs, events, opening, levels, start, end):
    main, peer = [
        metrics(leg[start:end], orders[start:end], leg[start - 1]["equity"] if start else base)
        for leg, orders, base in zip(legs, events, opening, strict=True)
    ]
    positions = sum(legs[0][i]["holdings"] != legs[1][i]["holdings"] for i in range(start, end))
    different = sum(trades(events[0][i]) != trades(events[1][i]) for i in range(start, end))
    return {
        "start": legs[0][start]["at"][:10],
        "end": legs[0][end - 1]["at"][:10],
        "days": end - start,
        "strategy": main,
        "control": peer,
        "positionDays": positions,
        "fillDays": different,
        "gap": main["net"] - peer["net"],
        "drawdownGap": main["drawdown"] - peer["drawdown"],
        "benchmark": levels[end] / levels[start] - 1 if all(levels[start : end + 1]) else None,
    }


def decide(total, blocks):
    if total["benchmark"] is None:
        return Verdict.INCOMPLETE, "同期沪深 300 收盘数据不完整"
    if total["days"] < WINDOW:
        return Verdict.WATCH, f"还需 {WINDOW - total['days']} 个共同收盘日"
    if any(total[side]["expired"] for side in ("strategy", "control")):
        return Verdict.WATCH, "有计划错过撮合窗口，先复核执行"
    if not all(total[side]["fills"] for side in ("strategy", "control")):
        return Verdict.WATCH, "至少一方没有实际成交"
    if not total["fillDays"] or not all(b["positionDays"] for b in blocks):
        return Verdict.WATCH, "缺少成交差异，或至少一段持仓始终相同"
    if all(b["gap"] > 0 and b["strategy"]["net"] > max(0.0, b["benchmark"]) + 1e-12 for b in blocks):
        if total["drawdownGap"] > 1e-12:
            return Verdict.WATCH, "两段均领先，但全期最大回撤扩大"
        return Verdict.PRIORITY, "两段均盈利且领先对照和沪深 300，全期回撤未扩大"
    if all(b["gap"] < 0 and b["strategy"]["net"] < b["benchmark"] - 1e-12 for b in blocks):
        if total["drawdownGap"] < -1e-12:
            return Verdict.WATCH, "两段均落后，但全期最大回撤缩小"
        return Verdict.REVIEW, "两段均落后对照和沪深 300，全期回撤未改善"
    return Verdict.WATCH, "两段表现尚未形成一致结论"


def settled_window(db, store, job, study, cutoff, *, window=WINDOW, include_time=False):
    pair = sorted(study["versions"], key=lambda v: v["control"])
    if (
        len(pair) != 2
        or [v["control"] for v in pair] != [False, True]
        or pair[0]["id"] == pair[1]["id"]
        or pair[0]["capital"] != pair[1]["capital"]
        or not finite(pair[0]["capital"])
        or pair[0]["capital"] <= 0
    ):
        raise ValueError("需要同本金的主策略和对照两个独立账户")
    accounts = [load_leg(db, job, study["family"], v, cutoff, window) for v in pair]
    dates = [[p["at"][:10] for p in closes] for _, closes in accounts]
    if not any(dates):
        return None
    if dates[0] != dates[1]:
        raise ValueError("双方收盘日期不一致，等待共同结算")
    days = dates[0][-window:]
    prior = previous_session(date.fromisoformat(days[0]))
    if not prior or not all(
        consecutive_observed_sessions(a, b) for a, b in pairwise([prior, *map(date.fromisoformat, days)])
    ):
        raise ValueError("缺少连续交易日或交易日历")
    if days[0] <= study["holdout"]["end"]:
        raise ValueError("模拟区间与历史回测重叠")
    legs, events, opening = [], [], []
    for version, (started, closes) in zip(pair, accounts, strict=True):
        if not all(valid_close(p) for p in closes):
            raise ValueError("收盘估值、持仓市值或权益尚未核平")
        before = closes[0] if len(closes) > window else None
        if before and before["at"][:10] != str(prior):
            raise ValueError("缺少区间前一交易日收盘")
        if not before and not str(prior) <= started[:10] <= days[0]:
            raise ValueError("开户后缺少首个收盘日")
        legs.append(closes[-window:])
        opening.append(before["equity"] if before else version["capital"])
        events.append(
            executions(
                db,
                version["id"],
                before["at"] if before else started,
                legs[-1],
                before["holdings"] if before else {},
                include_time=include_time,
            )
        )
    span = [str(prior), *days]
    prices = performance_ledger.benchmark_levels(store, span, 100000.0)
    levels = [prices.get(d) for d in span]
    return span, legs, events, opening, levels


def evaluate(db, store, job, study, cutoff):
    window = settled_window(db, store, job, study, cutoff, include_time=True)
    if not window:
        return {"verdict": Verdict.WATCH, "reason": "等待配对账户首次收盘", "days": 0}
    span, legs, events, opening, levels = window
    days = span[1:]
    total = segment(legs, events, opening, levels, 0, len(days))
    blocks = [
        segment(legs, events, opening, levels, i, min(i + BLOCK, len(days))) for i in range(0, len(days), BLOCK)
    ]
    verdict, reason = decide(total, blocks)
    expected = (
        previous_session(cutoff.date() + timedelta(days=1))
        if cutoff.time() >= time(15)
        else previous_session(cutoff.date())
    )
    if not expected or str(expected) != days[-1]:
        verdict, reason = Verdict.INCOMPLETE, "尚无最近交易日的共同收盘记录"
    return {"verdict": verdict, "reason": reason, "blocks": blocks, "days": len(days), "total": total,
            "recent": recent_pair.daily(legs, events, levels)}


def review(db, store, job, study, cutoff=None):
    try:
        report = evaluate(db, store, job, study, cutoff or datetime.now(SHANGHAI))
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        reason = str(error) if type(error) is ValueError else "缺少完整的账户或成交明细"
        report = {"verdict": Verdict.INCOMPLETE, "reason": reason, "days": 0}
    return dict(report, window=WINDOW, blockDays=BLOCK)


def brief(report):
    return {k: v for k, v in report.items() if k not in ("blocks", "recent")}
