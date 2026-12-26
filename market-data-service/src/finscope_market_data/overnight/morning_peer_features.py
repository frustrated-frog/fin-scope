"""Causal inputs for the offline morning stock comparison. No full-day screening here."""
import numpy as np
import pandas as pd

from finscope_market_data.overnight import direction_dataset, engine, morning_scan_panel
from finscope_market_data.overnight.tail_selection import CUTOFFS

WINDOWS = (5, 20, 60)
PREFIX = ('last', 'amount', 'open', 'high', 'low', 'first', 'firstAmount', 'ten', 'tenAmount')
EXTRA = ('price', 'logAmount', 'intradayMinusOvernight', 'morning', 'firstMove', 'afterFirst',
         'sinceTen', 'logFirstShare', 'logTenShare', 'morningMinusGap', 'firstRange', 'dayMinusGap', 'priceScale')
HISTORY = ('boundedMove', 'absoluteMove', 'up', 'flat')
COLUMNS = (*direction_dataset.FEATURES, *EXTRA, *(f'{name}{n}' for n in WINDOWS for name in HISTORY))


def _prefix(bars, cut):
    stamps = engine.expected_times(cut)
    if any(t not in bars for t in stamps):
        return None
    first, ten = bars['09:35'], bars['10:00']
    return (bars[cut].close, sum(bars[t].amount for t in stamps), first.open, first.high,
            first.low, first.close, first.amount, ten.close, ten.amount)


def _observe(tape, prefixes, index, signals):
    for i, (day, market) in enumerate(tape):
        # Let the existing collector validate dates, codes and bar stamps before copying observations.
        yield day, market
        if i >= signals:
            continue
        for code, bars in market.items():
            for cut in CUTOFFS:
                row = _prefix(bars, cut)
                if row is not None:
                    prefixes[cut][i, index[code]] = row


def collect(tape, dates, codes, *, include_turnover=False):
    index = {c: j for j, c in enumerate(sorted(codes))}
    shape = len(dates) - 1, len(index), len(PREFIX)
    prefixes = {cut: np.full(shape, np.nan) for cut in CUTOFFS}
    stream = _observe(tape, prefixes, index, shape[0])
    panel = morning_scan_panel.collect(stream, dates, codes, include_turnover=include_turnover)
    return panel, prefixes


def history(mornings):
    """Use fixed exchange-day windows ending at ten on the signal day. Missing marks stay missing."""
    moves = pd.DataFrame(mornings)
    up = (moves > 0).astype(float).where(moves.notna())
    flat = (moves == 0).astype(float).where(moves.notna())
    series = (moves.clip(-.05, .05), moves.abs(), up, flat)
    return [s.rolling(n, min_periods=max(3, n // 2)).mean().to_numpy() for n in WINDOWS for s in series]


def inputs(vectors, prefixes, rolling):
    raw = vectors[:, :, :len(direction_dataset.FEATURES)]
    observed = np.isfinite(raw[:, :, 0])
    if (prefixes.shape != (*observed.shape, len(PREFIX)) or not np.isfinite(prefixes[observed]).all()
            or len(rolling) != len(HISTORY) * len(WINDOWS)):
        raise ValueError('Missing morning stock measurements')
    last, cash, opening, high, low, first, first_cash, ten, ten_cash = np.moveaxis(prefixes, -1, 0)
    morning, start = ten / opening - 1, first / opening - 1

    def feature(name):
        return raw[:, :, direction_dataset.FEATURES.index(name)]

    gap, day = feature('OPEN_GAP'), feature('INTRADAY_RETURN')
    balance = feature('MEAN_INTRADAY_5') - feature('MEAN_OVERNIGHT_5')
    log_cash = np.log1p(cash)
    extra = [last, log_cash, balance, morning, start, morning - start, day - morning,
             np.log1p(first_cash) - log_cash, np.log1p(ten_cash) - log_cash,
             morning - gap, (high - low) / opening, day - gap, feature('VOLATILITY') * last]
    features = np.concatenate([raw, np.stack([*extra, *rolling], axis=-1)], axis=-1)
    features[~observed] = np.nan
    if features.shape[2] != len(COLUMNS) or np.isinf(features).any():
        raise ValueError('Invalid morning stock features')
    return features
