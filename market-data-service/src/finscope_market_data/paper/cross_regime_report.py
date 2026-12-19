"""Match the preceding session's observable environment to actual paired equity changes."""

import json
from datetime import date, datetime
from functools import lru_cache
from itertools import pairwise
from math import fsum, isclose

from ..forecast.trading_calendar import consecutive_observed_sessions
from . import cross_environment as env
from . import cross_forward_review as forward
from .cross_enrollment import finite
from .cross_execution import ArchivedTape
from .cross_research_feedback import SIDES, complete, observation
from .engine import SHANGHAI, money
from .forward_attribution import has_execution_terms

MIN_DAYS = 10
MAX_ORDERS = 8
AXES = {"trend": env.TRENDS, "rotation": env.ROTATIONS}


def history(execution, phase, capital):
    sample = execution.get(phase) or {}
    for key, issue in (
        ("unresolvedActionDays", "公司权益待核"),
        ("staleMarks", "持仓估值陈旧"),
        ("missingRaw", "缺少未复权价格"),
    ):
        counts = [sample.get(side, {}).get(key) for side in SIDES]
        if all(type(v) is int and v >= 0 for v in counts) and any(counts):
            raise ValueError(f"{issue}，主策略 / 对照累计 {counts[0]} / {counts[1]} 次，暂停该段环境归因")
    if not complete(sample) or sample.get("capital") != capital or not finite(capital) or capital <= 0:
        raise ValueError("该段成交、估值或权益资料不完整，无法按环境核算")
    if any(sample["start"] <= d <= sample["end"] for d in execution.get("unavailableDates", {})):
        raise ValueError("该段有开盘行情缺口")
    curve = sample.get("curve") or []
    dates = [p[0] for p in curve]
    if (
        len(dates) < 2
        or len(dates) != sample["days"]
        or dates[0] != sample["start"]
        or dates[-1] != sample["end"]
        or not all(
            consecutive_observed_sessions(date.fromisoformat(a), date.fromisoformat(b)) for a, b in pairwise(dates)
        )
    ):
        raise ValueError("需要连续交易日和完整的整手净值序列")
    levels = [sample.get("indexCurve", {}).get(d) for d in dates]
    if (
        not finite(sample.get("benchmark"))
        or not finite(levels[-1])
        or not isclose(levels[-1] - 1, sample["benchmark"], abs_tol=1e-9)
    ):
        raise ValueError("沪深 300 基准与区间收益不符")
    events, books = [], []
    for i, (arm, key) in enumerate(zip(SIDES, ("orders", "controlOrders"), strict=True), 1):
        values = [r[i] for r in curve]
        if not finite(values[-1]) or not isclose(values[-1] - 1, sample[arm]["net"], abs_tol=1e-9):
            raise ValueError("净值与扣费收益不符")
        daily = {d: [] for d in dates[1:]}
        if not isinstance(sample.get(key), list):
            raise TypeError("未归档委托记录")
        for order in sample[key]:
            day = order["at"][:10]
            if day not in daily or order["action"] not in ("成交", "未成交"):
                raise ValueError("委托日期或状态不符")
            if order["action"] == "成交" and (
                not has_execution_terms(order) or not finite(order.get("fee")) or order["fee"] < 0
            ):
                raise ValueError("缺少成交数量、价格或税费")
            daily[day].append(order)
        fills = [o for o in sample[key] if o["action"] == "成交"]
        if len(fills) != sample[arm]["fills"] or money(fsum(o["fee"] for o in fills)) != money(
            sample[arm]["fees"]
        ):
            raise ValueError("实际成交笔数或费用与账本不符")
        books.append(values)
        events.append(list(daily.values()))
    return dates, books, events, [capital, capital], levels


def simulation(db, store, job, study, cutoff):
    window = forward.settled_window(db, store, job, study, cutoff)
    if not window:
        raise ValueError("等待配对账户首次共同收盘")
    days, legs, events, opening, levels = window
    if not all(finite(value) and value > 0 for value in levels):
        raise ValueError("同期沪深 300 收盘数据不完整")
    books = [[1.0, *[p["equity"] / base for p in closes]] for base, closes in zip(opening, legs, strict=True)]
    return days, books, events, opening, [v / levels[0] for v in levels]


def trades(orders):
    fills = [o for o in orders if o["action"] == "成交"]
    return {
        "fills": len(fills),
        "fees": money(fsum(o["fee"] for o in fills)),
        "expired": sum(o.get("reason") == "开盘撮合窗口已过" for o in orders),
        "count": len(orders),
        "orders": [
            {k: o[k] for k in ("code", "side", "quantity", "price", "fee", "action", "reason") if k in o}
            for o in orders[:MAX_ORDERS]
        ],
    }


def summary(records, label):
    if not records:
        return {"label": label, "days": 0, "reason": "区间内没有这类交易日"}
    n = len(records)
    result = {
        "label": label,
        "days": n,
        "changed": sum(r["changed"] for r in records),
        "positive": sum(r["gap"] > 1e-12 for r in records),
        "expired": sum(r[side]["expired"] for side in SIDES for r in records),
    }
    for key in ("main", "peer", "benchmark", "gap", "excess"):
        result[key] = fsum(r[key] for r in records)
    result["meanGap"] = result["gap"] / n
    best = max(records, key=lambda r: r["gap"])
    result["bestDay"] = best["day"]
    result["withoutBest"] = result["gap"] - best["gap"] if n > 1 else None
    for side in SIDES:
        result[side] = {
            "fees": money(fsum(r[side]["fees"] for r in records)),
            "fills": sum(r[side]["fills"] for r in records),
        }
    if label == env.UNKNOWN:
        result["reason"] = "缺少可核验的环境资料"
    elif n < MIN_DAYS:
        result["reason"] = f"不足 {MIN_DAYS} 日"
    elif result["expired"]:
        result["reason"] = "有错过开盘窗口的委托"
    elif not result["changed"]:
        result["reason"] = "组内无成交差异日"
    elif not all(result[side]["fills"] for side in SIDES):
        result["reason"] = "一方未成交"
    return result


def analyze(root, window, cutoff):
    dates, books, events, opening, levels = window
    for values in (*books, levels):
        if values[0] != 1 or not all(finite(v) and v > 0 for v in values):
            raise ValueError("缺少期初基准或连续有效的估值")

    @lru_cache(maxsize=512)
    def read(day):
        return env.load(root, day, cutoff)

    records = []
    for i, (signal, day) in enumerate(pairwise(dates)):
        market = env.context(read, signal, day)
        main, peer, index = (values[i + 1] - values[i] for values in (*books, levels))
        orders = [side[i] for side in events]
        records.append(
            {
                "signal": signal,
                "day": day,
                **market,
                "main": main,
                "peer": peer,
                "benchmark": index,
                "gap": main - peer,
                "excess": main - index,
                "strategy": trades(orders[0]),
                "control": trades(orders[1]),
                "changed": forward.trades(orders[0]) != forward.trades(orders[1]),
            }
        )
    return {
        "version": env.VERSION,
        "minimum": MIN_DAYS,
        "band": env.BAND,
        "base": dates[0],
        "end": dates[-1],
        "opening": opening,
        "rows": records,
        "total": summary(records, "全部"),
        "groups": {
            key: [summary([r for r in records if r[key] == label], label) for label in (*labels, env.UNKNOWN)]
            for key, labels in AXES.items()
        },
    }


def development_feedback(root, job, sample, capital, cutoff, unavailable):
    """Only prior development observations can suggest a new hypothesis. Never rank by the outcome."""
    try:
        if sample["end"] >= str(cutoff.date()):
            return []
        window = history({"development": sample, "unavailableDates": unavailable}, "development", capital)
        result = analyze(root, window, cutoff)
    except (ValueError, KeyError, IndexError, TypeError, AttributeError, ArithmeticError):
        return []
    if result["total"].get("reason"):
        return []
    sections = []
    for axis, title in (("trend", "市场趋势"), ("rotation", "前五行业轮动")):
        eligible = [row for row in result["groups"][axis] if not row.get("reason")]
        coverage = sum(row["days"] for row in eligible)
        if len(eligible) < 2 or 2 * coverage < result["total"]["days"]:
            continue
        lines = [
            f"{row['label']} {row['days']} 日 {row['meanGap'] * 100:+.3f}（{row['withoutBest'] * 100:+.2f}）"
            for row in eligible
        ]
        sections.append(f"{title}覆盖 {coverage}/{result['total']['days']} 日，" + "、".join(lines))
    if not sections:
        return []
    source = "含事后补建" if any(r.get("reconstructed") for r in result["rows"]) else "开盘前归档"
    detail = (
        f"按前一交易日收盘分组，{source}，仅供提出假设。主策略相对对照的日均扣费贡献差"
        "（括号内为剔除组内最佳日后的累计差），单位为期初本金的百分点。" + "。".join(sections) + "。"
    )
    return [observation(job, "开发段环境复盘", sample, detail)]


def report(lab, job, family, phase, source):
    if not job or not family:
        raise ValueError("请选择一项已完成的日频持仓研究")
    cutoff = datetime.now(SHANGHAI)
    with ArchivedTape.read(lab.path) as db:
        db.execute("BEGIN")
        record = db.execute(
            """SELECT j.request,w.result FROM paper_job j JOIN paper_walk_result w ON w.job=j.id
            WHERE j.id=? AND j.state='DONE'""",
            (job,),
        ).fetchone()
        if not record:
            raise ValueError("研究未完成或缺少档案")
        request, result = map(json.loads, record)
        study = result.get("studies", {}).get(family)
        if (
            not study
            or not study.get("portfolioAware")
            or request.get("personalStudy")
            or request.get("direction", {}).get("pool") != "MARKET_DAILY"
        ):
            raise ValueError("仅适用于全市场日频持仓研究")
        historical = "daily" if study.get("dailyExecution") else "minute"
        if source not in (historical, "forward"):
            raise ValueError("切换到原研究撮合方式后可查看环境归因")
        identity = {"job": job, "family": family, "phase": phase, "source": source}
        try:
            if source == "forward":
                window = simulation(db, lab.index_store, job, study, cutoff)
            else:
                execution = study["dailyExecution" if source == "daily" else "execution"]
                window = history(execution, phase, request["capital"])
            return identity | analyze(lab.path.parent, window, cutoff)
        except (KeyError, TypeError, IndexError, AttributeError, ArithmeticError, json.JSONDecodeError):
            return identity | {"reason": "研究缺少完整的配对账本或行情"}
        except ValueError as error:
            return identity | {"reason": str(error)}
