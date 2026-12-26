"""Paired calendar-month evidence. Rolling windows are descriptive, never independent trials."""
from calendar import monthrange
from datetime import date, timedelta

import numpy as np
from statsmodels.stats.multitest import multipletests

from ..forecast.bootstrap import moving_block_indices
from ..research_calendar import sessions
from .protocol import CANDIDATES, END, FIRST_SIGNAL

ITERATIONS = 10_000
BLOCK = 3
MIN_MONTHS = 18


def intervals(days):
    """End-exclusive positions in daily P&L, with one extra preceding point in every price path."""
    partitions = {"full": [], "development": [], "validation": [], "holdout": []}
    for i, day in enumerate(days):
        partitions["full"].append(i)
        if day > str(END):
            key = "extension"
        elif day < "2024":
            key = "development"
        elif day < "2025":
            key = "validation"
        else:
            key = "holdout"
        partitions.setdefault(key, []).append(i)
        partitions.setdefault(day[:4], []).append(i)
    return {k: (v[0], v[-1] + 1) for k, v in partitions.items() if v}


def month_points(days):
    """Return indices into [opening wealth, day-1 wealth, ..., day-n wealth]."""
    endpoints = [0] + [i for i in range(1, len(days)) if days[i][:7] != days[i - 1][:7]]
    end = date.fromisoformat(days[-1])
    last = end.replace(day=monthrange(end.year, end.month)[1])
    if end == last or not list(sessions(end + timedelta(days=1), last)):
        endpoints.append(len(days))
    return endpoints


def drawdown(nav):
    x = np.asarray(nav, dtype=float)
    return float(np.min(x / np.maximum.accumulate(x)) - 1)


def change(nav, start, end):
    return float(nav[end] / nav[start] - 1)


def rolling(days, wealth, benchmark, passive):
    points = month_points(days)
    dates = (FIRST_SIGNAL, *days)
    rows = []
    for start, end in zip(points, points[12:]):
        net = change(wealth, start, end)
        index = change(benchmark, start, end)
        rows.append(dict(start=dates[start + 1], end=dates[end], net=net, benchmark=index,
                         excess=net - index, vsPassive=net - change(passive, start, end)))
    if not rows:
        return dict(count=0, wins=0, aboveGoal=0, worst=None, best=None, last=None)
    return dict(count=len(rows), wins=sum(r["excess"] > 0 for r in rows),
                aboveGoal=sum(r["excess"] >= .50 for r in rows),
                worst=min(rows, key=lambda r: r["excess"]), best=max(rows, key=lambda r: r["excess"]),
                last=rows[-1])


def monthly_excess(days, wealth, passive):
    points = [i for i in month_points(days)
              if i and "2025" <= days[i - 1] <= str(END)]
    if not points:
        return np.array([])
    start = next(i for i, day in enumerate(days) if day >= "2025")
    # Every completed month, including the first one, starts at prior month-end wealth.
    return np.array([change(wealth, a, b) - change(passive, a, b)
                     for a, b in zip([start, *points[:-1]], points)])


def paired_tests(samples, iterations=ITERATIONS, *, family=CANDIDATES):
    """Shared circular block draws, centered two-sided null and a fixed hypothesis family."""
    counts = {len(samples[key]) for key in family}
    if len(counts) != 1 or len(set(family)) != len(family) or iterations < 100:
        raise ValueError("配对月份或重采样次数无效")
    n = counts.pop()
    base = dict(months=n, block=BLOCK, iterations=0, mean=None, lower=None, upper=None, p=None, adjusted=None)
    if n < MIN_MONTHS:
        return {key: dict(base) for key in family}
    values = np.asarray([samples[k] for k in family], dtype=float)
    if not np.isfinite(values).all():
        raise ValueError("超额收益包含无效值")
    draws = np.array([moving_block_indices(n, block_length=BLOCK, seed=20261226 + i)
                      for i in range(iterations)])
    means = values.mean(axis=1)
    boot = values[:, draws].mean(axis=2)
    low, high = np.quantile(boot, [.025, .975], axis=1)
    exceed = (np.abs(boot - means[:, None]) >= np.abs(means[:, None])).sum(axis=1)
    raw = (exceed + 1.) / (iterations + 1.)
    degenerate = np.std(boot, axis=1) < 1e-12
    raw[degenerate] = 1.
    corrected = multipletests(raw, method="holm")[1]
    return {key: dict(base, iterations=iterations, mean=float(means[i]), lower=float(low[i]), upper=float(high[i]),
                      p=None if degenerate[i] else float(raw[i]),
                      adjusted=None if degenerate[i] else float(corrected[i]))
            for i, key in enumerate(family)}
