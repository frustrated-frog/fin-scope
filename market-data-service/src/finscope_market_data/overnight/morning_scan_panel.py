"""Historical tail inputs shared by every training schedule. Do not use a later price to select names."""
from collections import deque
from datetime import date

import numpy as np

from finscope_market_data.overnight import continuation, direction_dataset, engine, morning_market_shift
from finscope_market_data.overnight import opening_scan, opening_scan_replay
from finscope_market_data.overnight.tail_selection import CUTOFFS

FEATURE_DIM = len(continuation.inputs([0.] * len(direction_dataset.FEATURES)))
# The same entry denominator and fee cancel in the comparison, as in morning_move.samples.
ENTRY = {'14:30': '14:40', '14:45': '14:55'}
COST = .002


def opening_move(bars):
    """Unadjusted open to ten. A one-price bar with turnover is still a price observation."""
    first, last = bars.get('09:35'), bars.get('10:00')
    if not first or not last or first.amount <= 0 or last.amount <= 0:
        return None
    return last.close / first.open - 1


def outcomes(entry, following):
    """Return the trade-proxy increment and the less restrictive open-to-ten price move separately."""
    price = opening_move(following)
    if price is None:
        return None, None
    first, last = following['09:35'], following['10:00']
    if (not entry or entry.amount <= 0 or entry.high == entry.low
            or first.high == first.low or last.high == last.low):
        return None, price
    return (last.close / entry.open - 1 - COST) - (first.open / entry.open - 1 - COST), price


class Panel:
    """The date and code axes are fixed before reading any bars, including fully missing sessions."""

    def __init__(self, dates, codes):
        self.dates = np.asarray(dates)
        self.index = {code: j for j, code in enumerate(sorted(codes))}
        shape = len(dates) - 1, len(codes)
        self.x = {cut: np.full((*shape, FEATURE_DIM), np.nan) for cut in CUTOFFS}
        self.moves = {cut: np.full(shape, np.nan) for cut in CUTOFFS}
        self.prices = np.full(shape, np.nan)
        # Index t observes the morning of t, unlike prices[t] which settles on t+1.
        self.mornings = np.full(shape, np.nan)
        self.lists = {'price': [], 'volume': []}
        self.price_turnover = []

    def observe(self, index, market, history):
        for code, bars in market.items():
            move = opening_move(bars)
            if move is not None:
                self.mornings[index, self.index[code]] = move
        if len(history) < 6:
            return
        day = date.fromisoformat(self.dates[index].item())
        # The history includes every validated exchange day, including days with no observations.
        dates = [d for d, _ in history] + [day]
        prior = dict(zip(dates[1:], dates[:-1], strict=True))
        for code, bars in market.items():
            previous = {d: session[code] for d, session in history if code in session}
            if len(previous) < 6:
                continue
            complete = set(previous)
            grouped = {**previous, day: bars}
            for cut in CUTOFFS:
                features = direction_dataset.direction_features(
                    grouped, day, cut, code, complete_dates=complete, prior_session=prior.get)
                if features is not None:
                    self.x[cut][index, self.index[code]] = continuation.inputs(features)

    def settle(self, index, previous, market):
        for code, bars in market.items():
            j = self.index[code]
            for cut in CUTOFFS:
                if not np.isfinite(self.x[cut][index, j, 0]):
                    continue
                entry = previous[code].get(ENTRY[cut])
                move, price = outcomes(entry, bars)
                self.moves[cut][index, j] = move
                self.prices[index, j] = price

    def training(self, cut, first, before):
        # The previous signal's outcome falls on the forecast date and is embargoed.
        block = self.moves[cut][first:before - 1]
        rows, names = np.nonzero(np.isfinite(block))
        rows += first
        return (self.dates[rows], self.dates[rows + 1], self.x[cut][rows, names], self.moves[cut][rows, names])


def collect(sessions, dates, codes, *, include_turnover=False):
    universe = opening_scan_replay.validate_universe(codes)
    if len(dates) < 2 or len(universe) < continuation.MIN_PEERS:
        raise ValueError('Insufficient sessions or securities to train a morning model')
    panel = Panel(dates, universe)
    scanners = {mode: opening_scan.HistoricalScan(mode == 'volume') for mode in panel.lists}
    history = deque(maxlen=6)
    previous = None
    for i, (expected, (day, market)) in enumerate(zip(dates, sessions, strict=True)):
        if day != expected:
            raise ValueError('Unexpected historical morning session')
        opening_scan_replay.validate_session(day, dates[i - 1] if i else None, market, universe)
        if i:
            panel.settle(i - 1, previous, market)
        if i == len(dates) - 1:
            continue
        for mode, scanner in scanners.items():
            if include_turnover and mode == 'price':
                selected, observed = scanner.scan_with_observations(day, market)
                panel.price_turnover.append({cut: morning_market_shift.turnover(observed[cut]) for cut in CUTOFFS})
            else:
                selected = scanner.scan(day, market)
            panel.lists[mode].append(selected)
        panel.observe(i, market, history)
        complete = {c: bars for c, bars in market.items() if engine.features(bars, '15:00') is not None}
        history.append((date.fromisoformat(day), complete))
        previous = market
    return panel
