"""Reconstruct earlier scan cohorts without peeking at later bars or future availability."""
from collections import deque
from datetime import datetime
from statistics import fmean
from zoneinfo import ZoneInfo

from finscope_market_data.overnight.automation import MAX_EVALUATION_CANDIDATES, SLOTS
from finscope_market_data.overnight.engine import expected_times
from finscope_market_data.overnight.scanner import SCANNABLE_CODE, OvernightCandidateScanner

SESSION = expected_times('15:00')
REFERENCE_DAYS = 5
SCAN_DEPTH = 200


def _volume(bars, stamps):
    if any(stamp not in bars or bars[stamp].volume is None for stamp in stamps):
        return None
    return sum(bars[stamp].volume for stamp in stamps)


def _snapshot(bars, previous, start, normal):
    stamps = expected_times(start)
    if previous is None or not all(stamp in bars for stamp in stamps):
        return None
    # Neither the closing bar nor completion of the rest of this session is required.
    prefix = [bars[stamp] for stamp in stamps]
    price = prefix[-1].close
    change = (price / previous - 1) * 100
    ratio = None
    if normal:
        volume = _volume(bars, stamps)
        if volume is None:
            return None
        ratio = volume / normal * len(SESSION) / len(stamps)
    return dict(f2=price, f3=round(change * 100) / 100, f6=sum(b.amount for b in prefix),
                f10=ratio, f15=max(b.high for b in prefix), f16=min(b.low for b in prefix), f17=prefix[0].open)


def _select(day, start, candidates, estimate_volume):
    if not candidates:
        return [], []
    when = datetime.fromisoformat(f'{day}T{start}')
    observed = when.replace(tzinfo=ZoneInfo('Asia/Shanghai')).timestamp()
    codes = set()
    for field in ('f6', 'f3'):
        ranking = sorted(candidates, key=lambda c: (-candidates[c][field], c))
        codes.update(ranking[:SCAN_DEPTH])
    if not any(SCANNABLE_CODE.fullmatch(c[:6]) for c in codes):
        return [], []
    # Only current codes are known. Never import a present-day stock name or ST flag.
    quotes = [dict(f12=c[:6], f14=c[:6], f124=observed, **candidates[c]) for c in sorted(codes)]
    result = OvernightCandidateScanner.select(
        quotes, when, MAX_EVALUATION_CANDIDATES, allow_missing_ratio=not estimate_volume)
    selected = [{'code': r['instrumentCode'], 'lane': r['selectionLane'], 'score': r['priorityScore']}
                for r in result['candidates']]
    return selected, result['observations']


class HistoricalScan:
    """Use the immediately preceding close and up to five complete prior sessions of volume."""

    def __init__(self, estimate_volume):
        self.estimate_volume = estimate_volume
        self.previous = {}
        self.volumes = deque(maxlen=REFERENCE_DAYS)

    def _normal(self, code):
        if len(self.volumes) != REFERENCE_DAYS:
            return None
        daily = [v.get(code) for v in self.volumes]
        if None in daily:
            return None
        return fmean(daily)

    def scan(self, day, market):
        return self.scan_with_observations(day, market)[0]

    def scan_with_observations(self, day, market):
        """Return the preselection observations from the same scan, without advancing history twice."""
        snapshots = {cutoff: {} for _, cutoff in SLOTS}
        for code, bars in market.items():
            normal = self._normal(code) if self.estimate_volume else None
            if self.estimate_volume and not normal:
                continue
            for start, cutoff in SLOTS:
                row = _snapshot(bars, self.previous.get(code), start, normal)
                if row:
                    snapshots[cutoff][code] = row
        cohorts, observed = {}, {}
        for start, cutoff in SLOTS:
            cohorts[cutoff], observed[cutoff] = _select(day, start, snapshots[cutoff], self.estimate_volume)
        self.previous = {c: bars['15:00'].close for c, bars in market.items() if '15:00' in bars}
        if self.estimate_volume:
            self.volumes.append({c: _volume(bars, SESSION) for c, bars in market.items()})
        return cohorts, observed
