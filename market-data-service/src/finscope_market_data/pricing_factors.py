"""Point-in-time style spreads, with weights assigned before the close-to-close interval."""
from bisect import bisect_right
from datetime import date, datetime, time
from statistics import fmean

import numpy as np

from .factor_horizons import buckets
from .forecast.trading_calendar import previous_session
from .risk_factors import SHANGHAI

STYLES = {
    "size": ("规模", "小市值 − 大市值", "cap", -1),
    "value": ("价值", "高账面市值比 − 低账面市值比", "pb", 1),
    "profit": ("盈利", "高加权 ROE − 低加权 ROE", "roe", 1),
    "momentum": ("动量", "20 日强动量 − 弱动量", "relative_momentum_20", 1),
    "lowVol": ("低波", "20 日低波动 − 高波动", "volatility_20", -1),
}
KEYS = ("market", *STYLES)


def leg(groups, bucket, returns, members):
    assigned = [key for key, group in groups.items() if group == bucket]
    observed = [returns[key] for key in assigned if key in returns]
    return dict(assigned=len(assigned), n=len(observed), mean=fmean(observed) if observed else None,
                examples=[members[k].get("name") or members[k]["code"] for k in assigned[:3]])


def build(panel, rf, rolling_valuation=True):
    dates = [s[0] for s in panel.slices]
    rows = []
    for day in panel.dates:
        prior = panel.aligned.get(day)
        index_return = panel.returns.get(panel.benchmark, {}).get(day)
        row = dict(day=day, prior=prior, formed=None, membership=None, legs={},
                   values={key: None for key in KEYS})
        rows.append(row)
        if not prior:
            continue
        if index_return is not None:
            row["values"]["market"] = index_return - rf
        # Use the preceding session's opening information to form a portfolio for its closing auction.
        opening = datetime.combine(date.fromisoformat(prior), time(9, 30), SHANGHAI)
        i = bisect_right(dates, opening) - 1
        formation = previous_session(opening.date())
        if i < 0 or formation is None:
            continue
        _, source_day, members = panel.slices[i]
        formed = formation.isoformat()
        # A rolling valuation pool needs that day's published membership. Fixed pools are handled upstream.
        if not members or (rolling_valuation and source_day != formed):
            continue
        frame, _ = panel.features.frame(members, formed, opening.replace(tzinfo=None).isoformat())
        bar = panel.features.dates.get(formed)
        if bar is None:
            continue
        eligible = panel.features.keys[np.isfinite(panel.features.close[bar])]
        frame = frame.loc[frame.index.isin(eligible)]
        row.update(formed=formed, membership=source_day)
        returns = {k: panel.returns[k][day] for k in frame.index if day in panel.returns.get(k, {})}
        for key, (_, _, field, direction) in STYLES.items():
            scores = frame[field].dropna()
            if field in ("pb", "cap"):
                scores = scores[scores > 0]
            if field == "pb":
                scores = 1. / scores
            groups = buckets(list((scores * direction).items()))
            high = leg(groups, 2, returns, members)
            low = leg(groups, 0, returns, members)
            row["legs"][key] = dict(high=high, low=low)
            if high["n"] and low["n"]:
                row["values"][key] = high["mean"] - low["mean"]
    return rows
