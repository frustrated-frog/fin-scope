"""Reconcile intervals between recorded closes against a same-capital CSI 300 investment."""
from bisect import bisect_left
from collections import defaultdict
from datetime import date
import json
import logging
from math import isfinite
import sqlite3

from fastapi import HTTPException
from pydantic import ValidationError

from ..forecast.trading_calendar import consecutive_observed_sessions
from ..risk_factors import BENCHMARK
from . import account_risk, attribution, forward_attribution, strategy_basket
from .engine import money

log = logging.getLogger(__name__)


def benchmark_prices(store, days):
    """Accept exactly one complete, traded CSI 300 bar per requested day."""
    if not store or not days:
        return {}
    span = (date.fromisoformat(days[-1]) - date.fromisoformat(days[0])).days
    try:
        bars = store.daily_history_as_of(BENCHMARK, days[-1], span + 2)
    except (sqlite3.OperationalError, ValidationError) as error:
        log.warning("沪深 300 日线暂不可用，保留基准缺口 %s %s", days[-1], type(error).__name__)
        return {}
    selected, prices = set(days), {}
    for bar in bars:
        d = bar.trade_date
        if d in selected:
            valid = bar.is_complete and bar.volume > 0 and isfinite(bar.close) and bar.close > 0
            prices[d] = bar.close if valid and d not in prices else None
    return prices


def benchmark_levels(store, days, opening):
    prices = benchmark_prices(store, days)
    base = prices.get(days[0]) if days else None
    return {d: money(opening * value / base) for d, value in prices.items() if value} if base else {}


def review_benchmarks(store, book, capital, points):
    """Reconcile legacy or missing closes in the response only. Never rewrite paper_point."""
    pending = [p for p in points if p["at"][11:16] == "15:00"
               and (not p.get("benchmarkSource") or p.get("benchmark") is None)]
    base, origin = book.get("crossIndexBase"), book.get("crossIndexBaseDay")
    if not pending or not (base or origin):
        return
    days = {p["at"][:10] for p in pending}
    if not base:
        days.add(origin)
    prices = benchmark_prices(store, sorted(days))
    base = base or prices.get(origin)
    for point in pending:
        price = prices.get(point["at"][:10])
        value = money(capital * price / base) if price and base else None
        if value != point.get("benchmark"):
            point["recordedBenchmark"] = point.get("benchmark")
        point.update(benchmark=value, benchmarkSource="DAILY_BARS_REVIEW" if value else "MISSING")


def selected_days(closes, start, end):
    dates = sorted(closes)
    for bound in (start, end):
        if bound and str(bound) not in closes:
            raise HTTPException(422, "区间端点必须是该账本已保存的有效收盘日")
    if start and end and start >= end:
        raise HTTPException(422, "期末收盘日须晚于期初收盘日")
    days = [d for d in dates if (not start or d >= str(start)) and (not end or d <= str(end))]
    if not start:
        days = days[-61:]
    return dates, days


def ledger_closes(points):
    closes, seen = {}, set()
    for p in points:
        if p["at"][11:16] != "15:00":
            continue
        day = p["at"][:10]
        if day in seen:
            closes.pop(day, None)
        elif isfinite(p["equity"]) and p["equity"] >= 0:
            closes[day] = p
        seen.add(day)
    return closes


def forward_inputs(db, version, closes, days, book):
    evidence = {}
    for day in days:
        point = closes[day]
        values, _, rights = account_risk.valuation(db, point, book)
        if values is not None:
            evidence[day] = (values, point["cash"], rights or 0., point.get("stale", []))
    return evidence, forward_fills(db, version, closes[days[0]]["at"], closes[days[-1]]["at"])


def forward_fills(db, version, after, through):
    """Only trades after the opening valuation and through the closing valuation."""
    fills = []
    rows = db.execute("""SELECT p.at,json_extract(p.point,'$.events') FROM paper_point p
                        WHERE p.id=? AND p.at>? AND p.at<=? ORDER BY p.at""",
                      (version, after, through))
    for at, events in rows:
        if events is None:
            return None
        fills.extend(dict(e, at=at) for e in json.loads(events) if e["action"] == "成交")
    return fills


def closing_point(point, mark):
    data = dict(at=point["at"], equity=point["equity"])
    if mark:
        values, _, rights, _ = mark
        data.update(positionValues=values, receivable=rights)
    return data


def intervals(closes, days, marks, fills, levels):
    groups = defaultdict(list)
    if fills is not None:
        stamps = [closes[d]["at"] for d in days]
        for fill in fills:
            index = bisect_left(stamps, fill["at"])
            if 0 < index < len(days):
                groups[days[index]].append(fill)
    rows = []
    for left, right in zip(days, days[1:]):
        prior = closing_point(closes[left], marks.get(left))
        point = closing_point(closes[right], marks.get(right))
        net = money(point["equity"] - prior["equity"])
        changes = groups[right]
        fees = money(sum(e["fee"] for e in changes)) if fills is not None else None
        market = money(levels[right] - levels[left]) if left in levels and right in levels else None
        point["events"] = changes
        parts = forward_attribution.summarize([point], prior, prior["equity"], net, fees) if fees is not None else {}
        stocks = parts.get("stocks")
        stale = set(marks[left][3]) | set(marks[right][3]) if left in marks and right in marks else set()
        for stock in stocks or []:
            code = stock["code"]
            stock.update(openingValue=prior["positionValues"].get(code, 0), closingValue=point["positionValues"].get(code, 0),
                         stale=code in stale)
        rows.append(dict(start=left, end=right, daily=consecutive_observed_sessions(date.fromisoformat(left), date.fromisoformat(right)),
                         opening=prior["equity"], closing=point["equity"], net=net, market=market, marketClosing=levels.get(right),
                         gap=money(net - market) if market is not None else None,
                         cash=closes[right].get("cash") if right not in marks else marks[right][1],
                         stocks=stocks, fees=fees, fills=len(changes) if fees is not None else None,
                         rights=parts.get("receivableChange"), residual=parts.get("residual")))
    return rows


def analyze(lab, version, source, start=None, end=None):
    with lab.db() as db:
        db.execute("BEGIN")
        if source == "HISTORY":
            spec, history = attribution.read_version(db, version)
            closes = ledger_closes(history.get("curve", []))
        else:
            account = db.execute("SELECT book FROM paper_account WHERE id=?", (version,)).fetchone()
            if not account:
                raise HTTPException(404, "模拟账户不存在")
            records = db.execute("""SELECT point FROM paper_point WHERE id=?
                                  AND substr(at,12,5)='15:00' ORDER BY at""", (version,))
            closes = ledger_closes(json.loads(row[0]) for row in records)
        dates, days = selected_days(closes, start, end)
        metadata = dict(source=source, dates=dates, benchmark=BENCHMARK)
        if len(days) < 2:
            return dict(**metadata, state="INSUFFICIENT_CLOSES", rows=[])
        if closes[days[0]]["equity"] <= 0:
            raise HTTPException(422, "期初收盘权益须为正数，请选择其他区间")
        if source == "FORWARD":
            marks, fills = forward_inputs(db, version, closes, days, json.loads(account["book"]))
    if source == "HISTORY":
        fills = strategy_basket.historical_fills(history)
        series = dict(capital=spec["capital"], closes=closes, fills=fills, fees=history.get("fees") if fills is not None else None,
                      snapshots=history.get("classicSnapshots", []))
        missing = [d for d in days if "positionValues" not in closes[d]]
        marks = strategy_basket.historical_marks(lab, series, missing)
        # Newer ledgers archive the actual closing mark even without a replayable snapshot.
        for day in days:
            p = closes[day]
            if "positionValues" in p and "receivable" in p:
                values = p["positionValues"]
                if abs(p["cash"] + sum(values.values()) + p["receivable"] - p["equity"]) <= .011 + .005 * len(values):
                    marks[day] = values, p["cash"], p["receivable"], p.get("stale", [])
    opening, closing = closes[days[0]]["equity"], closes[days[-1]]["equity"]
    levels = benchmark_levels(lab.index_store, days, opening)
    rows = intervals(closes, days, marks, fills, levels)
    peak, drawdown = opening, 0.
    for row in rows:
        peak = max(peak, row["closing"])
        drawdown = max(drawdown, 1 - row["closing"] / peak)
    net = money(closing - opening)
    market = money(levels[days[-1]] - opening) if days[-1] in levels else None
    return dict(**metadata, state="READY", start=days[0], end=days[-1], opening=opening, closing=closing,
                net=net, market=market, gap=money(net - market) if market is not None else None,
                marketOpening=levels.get(days[0]), maxDrawdown=drawdown, covered=sum(r["market"] is not None for r in rows),
                fees=money(sum(r["fees"] for r in rows)) if fills is not None else None, rows=rows)
