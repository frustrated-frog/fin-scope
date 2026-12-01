"""Risk, liquidity and single-period industry attribution for a dated portfolio."""

from collections import defaultdict
from datetime import date
import json
from math import sqrt
from pathlib import Path
from statistics import fmean, median, pstdev

from ..forecast.trading_calendar import consecutive_observed_sessions
from ..overnight.engine import expected_times
from .portfolio_math import aligned_covariance

UNKNOWN = "未分类"
CASH = "现金"
SLOTS = set(expected_times("15:00"))


def sectors_as_of(db_path, day, codes):
    root = Path(db_path).parent
    archive = root / "quant" / "industry-membership-history.json"
    directory = root / "stock-discovery-constituents.json"
    snapshots = json.loads(archive.read_text()) if archive.is_file() else []
    names = (
        json.loads(directory.read_text()).get("sectors", {})
        if directory.is_file()
        else {}
    )
    active = {}
    for row in sorted(snapshots, key=lambda r: r["available_on"]):
        key = row["industry"]
        if key.startswith("881") and row["available_on"] <= day:
            active[key] = set(row["codes"])
    groups = {}
    for code in codes:
        matches = [key for key, members in active.items() if code in members]
        groups[code] = UNKNOWN
        if len(matches) == 1:
            key = matches[0]
            groups[code] = names.get(key, {}).get("sector_name") or key
    return groups


def sessions(sources, codes):
    """Merge overlapping snapshots only when the same observation agrees."""
    tape = defaultdict(dict)
    for source in sources:
        for at, bars in source["frames"].items():
            for code in codes.intersection(bars):
                bar = bars[code]
                existing = tape[at].get(code)
                if existing is not None and vars(existing) != vars(bar):
                    raise ValueError("策略的冻结行情存在冲突")
                tape[at][code] = bar
    closes, actions, volume = (
        {},
        defaultdict(set),
        defaultdict(lambda: defaultdict(list)),
    )
    for at in sorted(tape):
        bars, day, clock = tape[at], at[:10], at[11:16]
        if clock == "15:00":
            closes[day] = {c: b.close for c, b in bars.items() if b.close > 0}
        for c, b in bars.items():
            if b.actions:
                actions[day].add(c)
            if clock in SLOTS and not b.estimated:
                volume[c][day].append(b.volume)
    return closes, actions, volume


def adjacent(a, b):
    return consecutive_observed_sessions(date.fromisoformat(a), date.fromisoformat(b))


def price_window(code, days, closes, actions):
    if (
        not days
        or any(code not in closes[d] for d in days)
        or any(code in actions[d] for d in days[1:])
    ):
        return []
    return [closes[d][code] for d in days]


def session_window(closes, day, length):
    days = sorted(d for d in closes if d <= day)[-length:]
    if (
        len(days) != length
        or days[-1] != day
        or any(not adjacent(a, b) for a, b in zip(days, days[1:]))
    ):
        return []
    return days


def risk_inputs(codes, pool, closes, actions, day, window):
    days = session_window(closes, day, window + 1)
    series = {
        c: [
            dict(at=d, close=v)
            for d, v in zip(days, price_window(c, days, closes, actions))
        ]
        for c in codes
    }
    covered = sorted(
        c for c, rows in series.items() if len({r["close"] for r in rows}) > 1
    )
    cov, _ = (
        aligned_covariance(
            covered, {c: [dict(dailyWindow=series[c])] for c in covered}, window
        )
        if covered
        else (None, [])
    )
    covariance = {c: dict(zip(covered, row)) for c, row in zip(covered, cov or [])}
    scores = {}
    recent = session_window(closes, day, 6)
    for c in pool:
        rows = price_window(c, recent, closes, actions)
        if rows:
            scores[c] = rows[-1] / rows[0] - 1
    if len(scores) < 2:
        return covariance, {}
    mean, std = fmean(scores.values()), pstdev(scores.values())
    return covariance, {c: (v - mean) / std if std else 0.0 for c, v in scores.items()}


def risk(weights, cov, momentum):
    held = {c: w for c, w in weights.items() if w > 1e-12}
    tilt = (
        sum(w * momentum[c] for c, w in held.items())
        if held.keys() <= momentum.keys()
        else None
    )
    if not held.keys() <= cov.keys():
        return dict(vol=None, momentum=tilt, contributions={})
    marginal = {c: sum(w * cov[c][j] for j, w in held.items()) for c in held}
    variance = sum(held[c] * m for c, m in marginal.items())
    return dict(
        vol=sqrt(max(0, variance) * 252),
        momentum=tilt,
        contributions={c: held[c] * m / variance for c, m in marginal.items()}
        if variance > 0
        else {},
    )


def liquidity(volume, code, day):
    recent = sorted(
        (d, v)
        for d, v in volume.get(code, {}).items()
        if d <= day and len(v) == len(SLOTS)
    )[-20:]
    return median(sum(v) for _, v in recent) if recent else None


def attribution(weights, baseline, sectors, closes, actions, day, end, cost=0):
    """Brinson–Fachler with an explicit cash bucket; a missing leg takes the observed group return."""
    if not end or not adjacent(day, end):
        return dict(available=False, reason="尚无相邻交易日的冻结收盘行情", end=end)
    groups = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])
    for c in sorted(weights.keys() | baseline.keys()):
        p, b = weights.get(c, 0), baseline.get(c, 0)
        if max(p, b) <= 1e-12:
            continue
        if c not in closes[day] or c not in closes[end] or c in actions[end]:
            return dict(
                available=False,
                reason="有持权重的成分缺少可比收盘价或遇到公司行为",
                end=end,
            )
        growth = closes[end][c] / closes[day][c] - 1
        row = groups[sectors.get(c, UNKNOWN)]
        for i, v in enumerate((p, b, p * growth, b * growth)):
            row[i] += v
    groups[CASH] = [1 - sum(weights.values()), 1 - sum(baseline.values()), 0, 0]
    bench = sum(v[3] for v in groups.values())
    gross = sum(v[2] for v in groups.values())
    result = []
    for group, (p, b, pg, bg) in groups.items():
        rb = bg / b if b > 1e-12 else (pg / p if p > 1e-12 else 0)
        rp = pg / p if p > 1e-12 else rb
        result.append(
            dict(
                sector=group,
                weight=p,
                benchmark=b,
                allocation=(p - b) * (rb - bench),
                selection=b * (rp - rb),
                interaction=(p - b) * (rp - rb),
            )
        )
    return dict(
        available=True,
        end=end,
        rows=sorted(result, key=lambda r: -max(r["weight"], r["benchmark"])),
        gross=gross,
        benchmark=bench,
        cost=cost,
        active=gross - bench - cost,
        allocation=sum(r["allocation"] for r in result),
        selection=sum(r["selection"] for r in result),
        interaction=sum(r["interaction"] for r in result),
    )
