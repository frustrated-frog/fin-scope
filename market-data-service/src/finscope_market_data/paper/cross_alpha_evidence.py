"""Time-bounded factor diagnostics and paired A06 mechanism evidence."""
from bisect import bisect_right
from collections import Counter, defaultdict
from statistics import fmean

import numpy as np
import pandas as pd

from ..factor_evaluation import information
from ..factor_horizons import buckets
from ..research_panel import stock_key, valid_bar
from ..risk_factors import BENCHMARK
from .alpha_daily import get
from .cross_panel import period
from .cross_signals import FIELDS

HORIZONS = (5, 20, 60)


def forward_returns(panel, day, days):
    """Enter at the next adjusted open and measure only continuous, completed windows."""
    features = panel.features
    start = features.dates[day] + 1
    entry = days[start]
    keys = list(panel.members[day])
    columns = features.keys.get_indexer(keys)
    opens = np.array([
        bar[0] if valid_bar(bar := panel.prices.get(key, {}).get(entry), False) else np.nan
        for key in keys
    ])
    outcomes = {}
    for horizon in HORIZONS:
        end = start + horizon - 1
        if end >= len(days):
            break
        valid = np.isfinite(opens) & (features.streak[end, columns] >= horizon)
        values = features.close[end, columns[valid]] / opens[valid] - 1
        market = panel.index[days[end]] / panel.prices[BENCHMARK][entry][0] - 1
        outcomes[horizon] = pd.Series(values - market, index=np.asarray(keys)[valid])
    return outcomes


CLOCKS = {
    "OPEN_1": "次日开盘至再下一交易日开盘",
    "OPEN_2": "次日开盘至持有两日后的开盘",
    "OPEN_3": "次日开盘至持有三日后的开盘",
    "OPEN_5": "次日开盘至持有五日后的开盘",
    "WEEKLY": "每周信号的次日开盘至下一次周度调仓开盘",
    "MONTHLY": "每月信号的次日开盘至下一次月度调仓开盘",
}


def rebalance_dates(panel, phase, cadence):
    seen = set()
    chosen = []
    for day in panel.days:
        key = period(day, cadence)
        if day in phase and key not in seen and panel.members.get(day):
            seen.add(key)
            chosen.append(panel.features.dates[day])
    return chosen


def opening_windows(panel, phase):
    phase_set = set(phase)
    schedules = {cadence: rebalance_dates(panel, phase_set, cadence) for cadence in ("WEEKLY", "MONTHLY")}
    for day in phase:
        start = panel.features.dates[day] + 1
        for label in CLOCKS:
            if label.startswith("OPEN_"):
                exit_at = start + int(label[5:])
            else:
                choices = schedules[label]
                if start-1 not in choices:
                    continue
                next_choice = bisect_right(choices, start-1)
                if next_choice == len(choices):
                    continue
                exit_at = choices[next_choice] + 1
            if exit_at < len(panel.feature_days) and panel.feature_days[exit_at] in phase_set:
                yield day, label, start, exit_at


def opening_labels(panel, phase):
    outcome = defaultdict(dict)
    features = panel.features
    for day, label, start, exit_at in opening_windows(panel, phase):
        members = panel.members.get(day)
        if not members:
            continue
        entry, exit_day = panel.feature_days[start], panel.feature_days[exit_at]
        keys = np.asarray(list(members))
        columns = features.keys.get_indexer(keys)
        valid = features.streak[exit_at, columns] >= exit_at-start+1
        index = panel.prices[BENCHMARK]
        benchmark = index[exit_day][0] / index[entry][0] - 1
        paired = {}
        for key in keys[valid]:
            a, b = panel.prices[key].get(entry), panel.prices[key].get(exit_day)
            if valid_bar(a, False) and valid_bar(b, False):
                paired[key] = b[0] / a[0] - 1 - benchmark
        outcome[day][label] = pd.Series(paired, dtype=float)
    return outcome


def slice_metrics(score, outcome, industries=None):
    # Form buckets on all observed signals. Missing outcomes do not reassign ranks.
    if industries is not None:
        groups = score.groupby(industries)
        score = groups.rank(pct=True).where((groups.transform("size") >= 8) & (groups.transform("nunique") > 1)).dropna()
    labels = pd.Series(buckets(list(score.items())), dtype=int)
    outcomes = outcome.reindex(score.index)
    paired = int(outcomes.count())
    matched = outcomes.groupby(labels).agg(["count", "mean"]).reindex(range(3))
    counts = matched["count"].fillna(0).astype(int).tolist()
    means = [float(v) if np.isfinite(v) else None for v in matched["mean"]]
    info = information(score, {k: {1: v} for k, v in outcomes.dropna().items()}, 1) if paired >= 30 else {}
    return dict(ic=info.get("ic"), rankIc=info.get("rankIc"), stocks=paired, signals=len(score),
                buckets=means, counts=counts,
                spread=means[2] - means[0] if counts[0] >= 10 and counts[2] >= 10 else None)


def mean(values):
    valid = [v for v in values if v is not None]
    return fmean(valid) if valid else None


def summarize(rows):
    return dict(slices=len(rows), icDays=sum(r["rankIc"] is not None for r in rows),
                spreadDays=sum(r["spread"] is not None for r in rows),
                stocks=sum(r["stocks"] for r in rows), signals=sum(r["signals"] for r in rows),
                ic=mean([r["ic"] for r in rows]), rankIc=mean([r["rankIc"] for r in rows]),
                spread=mean([r["spread"] for r in rows]),
                buckets=[mean([r["buckets"][i] for r in rows]) for i in range(3)],
                counts=[sum(r["counts"][i] for r in rows) for i in range(3)])


def investigate(panel, phase, *, aligned=False):
    by_key = defaultdict(list)
    last = panel.features.dates[phase[-1]] + 1
    dates = panel.feature_days[:last]
    windows = opening_labels(panel, phase) if aligned else {}
    for day in phase:
        i = panel.features.dates[day]
        if i < 20 or (day not in windows if aligned else i + min(HORIZONS) >= last) or not panel.members.get(day):
            continue
        rows = panel.rows(day)
        if not rows:
            continue
        frame = pd.DataFrame.from_dict({stock_key(code): row for code, row in rows.items()}, orient="index")
        returns = windows.pop(day) if aligned else forward_returns(panel, day, dates)
        market_up = panel.index[day] >= panel.index[dates[i-20]]
        for field in FIELDS:
            # Earnings vintages that are months old should not be mistaken for new disclosure signals.
            source = frame[frame.filing_age.between(0, 20)] if field.startswith("earnings_") else frame
            score = source[field].dropna()
            for horizon, outcome in returns.items():
                for mode in ("POOL", "INDUSTRY"):
                    metrics = slice_metrics(score, outcome, frame.industry if mode == "INDUSTRY" else None)
                    by_key[field, horizon, mode].append((market_up, metrics))
    evidence = []
    for (field, horizon, mode), slices in by_key.items():
        evidence.append(dict(field=field, horizon=int(horizon[5:]) if aligned and horizon.startswith("OPEN_") else (None if aligned else horizon),
                             **({"clock": horizon} if aligned else {}), mode=mode,
                             **summarize([r for _, r in slices]),
                             upMarket=summarize([r for up, r in slices if up]),
                             downMarket=summarize([r for up, r in slices if not up])))
    return dict(start=phase[0], end=phase[-1], days=len(phase), metrics=evidence,
                **({"clocks": CLOCKS} if aligned else {}))


def a06_review(root):
    """Use the already frozen signal and replay archives. Never substitute missing cases."""
    study = get(root / "alpha-opportunity-study-v2.json", {})
    report = get(root / "reversal-comparison.json", {})
    replay = get(root / "reversal-order-replay.json", {})
    if not (study.get("rows") and study.get("split") and report.get("batches")):
        return None
    outcomes = defaultdict(list)
    paired = defaultdict(list)
    for row in study["rows"]:
        result = row.get("results", {}).get("open/3")
        if not result or row.get("features", {}).get("market") is None:
            continue
        phase = "开发" if row["day"] < study["split"] else "检验"
        if phase == "开发" and result["mature"] >= study["split"]:
            continue
        state = "下跌" if row["features"]["market"] < 0 else "非下跌"
        outcomes[phase, state].append((row["day"], result))
        for horizon in (2, 3, 5):
            base = row["results"].get(f"open/{horizon}")
            if not base or (phase == "开发" and base["mature"] >= study["split"]):
                continue
            for mode in ("pullback", "confirmation"):
                entry = row["results"].get(f"{mode}/{horizon}")
                if entry and entry["mature"] == base["mature"]:
                    paired[phase, state, horizon, mode].append((row["day"], entry["net"], base["net"]))
    return dict(start=study["start"], end=study["end"], split=study["split"],
                batches=[{k: batch[k] for k in ("phase", "version", "days", "net", "dd", "fills", "timing")}
                         for batch in report["batches"]], exits=report["exits"],
                counts={k: Counter(e.get("action") for e in events) for k, events in replay.items()},
                matchedEntries=[dict(phase=phase, market=state, horizon=horizon, mode=mode, n=len(rows),
                                     days=len({d for d, _, _ in rows}), net=mean([a for _, a, _ in rows]),
                                     opening=mean([b for _, _, b in rows]))
                                for (phase, state, horizon, mode), rows in sorted(paired.items())],
                outcomes=[dict(phase=phase, market=state, n=len(rows), days=len(set(d for d, _ in rows)),
                               mean=mean([r["net"] for _, r in rows]),
                               intraday=mean([r["intraday"] for _, r in rows]),
                               overnight=mean([r["overnight"] for _, r in rows]))
                          for (phase, state), rows in sorted(outcomes.items())])
