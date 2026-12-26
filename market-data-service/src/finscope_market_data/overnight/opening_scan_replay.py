"""Out-of-sample opening diagnostics on the previous day's reconstructed scanner lists."""
from collections import defaultdict, deque
from datetime import date, datetime, timedelta
import re

from finscope_market_data.forecast.trading_calendar import next_session, verified_through
from finscope_market_data.overnight import opening_activity, opening_flat_history, opening_scan, opening_transfer
from finscope_market_data.overnight import opening_location
from finscope_market_data.overnight import opening_transfer_metrics, opening_update as model
from finscope_market_data.overnight.tail_selection import MIN_PEERS

VERSION = 'opening-scan-replay-v1'
WARMUP = model.TRAIN_DAYS + model.CALIBRATION_DAYS
# Retrospective research only. Do not change the shared calendar of previously frozen studies.
# https://www.sse.com.cn/disclosure/dealinstruc/closed/c/c_20221227_5714459.shtml
# https://www.sse.com.cn/disclosure/dealinstruc/closed/c/c_20231226_5733941.shtml
# https://www.szse.cn/disclosure/notice/t20241223_611283.html
_HISTORICAL_CLOSURES = {
    2023: (('01-01', '01-02'), ('01-21', '01-27'), ('04-05', '04-05'), ('04-29', '05-03'),
           ('06-22', '06-24'), ('09-29', '10-06')),
    2024: (('01-01', '01-01'), ('02-09', '02-17'), ('04-04', '04-06'), ('05-01', '05-05'),
           ('06-10', '06-10'), ('09-15', '09-17'), ('10-01', '10-07')),
    2025: (('01-01', '01-01'), ('01-28', '02-04'), ('04-04', '04-06'), ('05-01', '05-05'),
           ('05-31', '06-02'), ('10-01', '10-08')),
}


def sessions(first, last):
    if first > last or first.year < min(_HISTORICAL_CLOSURES) or last.year > verified_through():
        raise ValueError('Unsupported scan replay dates')
    current = first
    while current <= last:
        holidays = _HISTORICAL_CLOSURES.get(current.year)
        if holidays:
            key = current.strftime('%m-%d')
            if current.weekday() < 5 and not any(start <= key <= end for start, end in holidays):
                yield str(current)
        elif next_session(current - timedelta(days=1)) == current:
            yield str(current)
        current += timedelta(days=1)


def validate_universe(codes):
    universe = set(codes)
    if (len(universe) != len(codes) or len(universe) < MIN_PEERS
            or any(not re.fullmatch(r'(?:6[0-9]{5}\.SH|[03][0-9]{5}\.SZ)', c) for c in codes)):
        raise ValueError('Invalid or duplicate scan universe')
    return universe


def validate_session(day, previous, market, universe):
    current = date.fromisoformat(day)
    first = date.fromisoformat(previous) + timedelta(days=1) if previous else current
    if list(sessions(first, current)) != [day]:
        raise ValueError('Expected consecutive verified exchange sessions')
    if not market.keys() <= universe:
        raise ValueError('Unexpected stock outside the declared scan universe')
    for bars in market.values():
        for stamp, bar in bars.items():
            if stamp not in opening_scan.SESSION or bar.ended_at != datetime.fromisoformat(f'{day}T{stamp}'):
                raise ValueError('Bar does not match its scan session or timestamp')


def _settle(day, first, stock):
    last = stock.get(model.TARGET)
    if model.usable(last, day, model.TARGET):
        value = last.close / first.close - 1
        return value, value
    if last and last.amount > 0 and last.high == last.low:
        return None, last.close / first.close - 1
    return None, None


def _references(market):
    result = {}
    for code, bars in market.items():
        pair = [bars.get(stamp) for stamp in ('14:30', '15:00')]
        if all(b and b.amount > 0 for b in pair):
            result[code] = [b.close for b in pair]
    return result


class _History:
    def __init__(self):
        self.previous = deque(maxlen=opening_flat_history.LOOKBACK)
        self.raw = defaultdict(dict)
        self.training = defaultdict(deque)
        self.cohorts = deque(maxlen=model.CALIBRATION_DAYS)
        self.refs = {}
        self.typical = {}

    def prepare(self, day, names, first):
        dates = tuple(self.previous)
        for code in names.intersection(first):
            ref, pair = opening_activity.reference_on(dates, self.raw[code])
            if ref:
                self.refs[day, code] = ref
            if pair:
                self.typical[day, code] = pair

    def predict(self, day, names, first, prior):
        if len(names) < MIN_PEERS:
            return None, 'NO_CANDIDATES'
        if len(self.cohorts) < model.CALIBRATION_DAYS:
            return None, 'NO_PRIOR'
        bars = {c: first[c] for c in sorted(names) if c in first}
        if not bars:
            return None, 'NO_QUOTES'
        split = self.cohorts[0][0]
        start = model.history_start(split)
        # An unquoted name is still a member. Dropping its history would change the fit.
        training = [r for c in names for r in self.training[c] if start <= r[0] < split]
        calibration = [r for _, batch in self.cohorts for r in batch]
        fitted = model.fit(training + calibration, day)
        if not fitted:
            return None, 'NO_MODEL'
        if fitted['calibrationStart'] != split or fitted['through'] >= day:
            raise ValueError('Invalid scan replay calibration boundary')
        rows = opening_transfer.predict_candidates(
            day, bars, self.cohorts, self.refs, self.typical, {'references': prior}, fitted, self.raw,
            tuple(self.previous))
        return dict(day=day, through=fitted['through'], trainId=fitted['trainingId'], calibrationStart=split,
                    trainingStart=fitted['start'], trainingThrough=fitted['trainingThrough'],
                    noQuote=sorted(names.difference(first)), rows=rows), None

    def close(self, day, names, first, market, forecast):
        # Keep bars only for the flat/shape lookbacks. Training needs older features, not older bars.
        if len(self.previous) == self.previous.maxlen:
            expired = self.previous[-1]
            for records in self.raw.values():
                records.pop(expired, None)
        self.previous.appendleft(day)
        if len(self.cohorts) == model.CALIBRATION_DAYS:
            start = model.history_start(self.cohorts[0][0])
            for samples in self.training.values():
                while samples and samples[0][0] < start:
                    samples.popleft()
        outcomes = {}
        batch = []
        for code, bar in first.items():
            move, price = _settle(day, bar, market[code])
            outcomes[code] = move, price
            self.raw[code][day] = bar, move
            if move is None:
                continue
            sample = day, code, model.features(bar), move
            self.training[code].append(sample)
            if code in names:
                batch.append(sample)
        if len(batch) >= MIN_PEERS:
            self.cohorts.append((day, sorted(batch)))
        if forecast:
            for row in forecast['rows']:
                row['move'], row['priceMove'] = outcomes[row['code']]


class _Trial:
    def __init__(self, estimate_volume):
        self.history = _History()
        self.scanner = opening_scan.HistoricalScan(estimate_volume)
        self.cohorts = {}
        self.lists = []
        self.days = []
        self.skipped = []

    def predict(self, previous, day, first, prior):
        names = {row['code'] for group in self.cohorts.values() for row in group}
        self.history.prepare(day, names, first)
        if previous:
            self.lists.append(dict(day=day, signal=previous, cohorts=self.cohorts))
        if len(self.lists) < WARMUP:
            return names, None
        forecast, reason = self.history.predict(day, names, first, prior)
        if forecast:
            self.days.append(forecast)
        else:
            self.skipped.append(dict(day=day, reason=reason, candidates=len(names)))
        return names, forecast

    def report(self, codes):
        combined = opening_transfer_metrics.combined_batches((d['day'], d['rows']) for d in self.days)
        if self.days and 'location' in self.days[0]:
            for target in ('move', 'priceMove'):
                combined[target]['openingLocation'] = opening_location.compare(self.days, target)
        return dict(version=VERSION, eligible=False, prospective=False, staticMembership=True,
                    estimateVolume=self.scanner.estimate_volume, warmupSessions=WARMUP, codes=sorted(codes),
                    lists=self.lists, days=self.days, skipped=self.skipped, combined=combined)


def compare(sessions, codes, *, modes=(False, True), location=False):
    """Read each market session once and lock all requested forecasts before matching any exits."""
    universe = validate_universe(codes)
    trials = {mode: _Trial(mode) for mode in modes}
    history = deque(maxlen=opening_location.LOOKBACK)
    previous, prior = None, {}
    for day, market in sessions:
        validate_session(day, previous, market, universe)
        first = {c: stock[model.START] for c, stock in market.items()
                 if model.usable(stock.get(model.START), day, model.START)}
        predictions = [t.predict(previous, day, first, prior) for t in trials.values()]
        if location:
            for _, forecast in predictions:
                if forecast:
                    forecast['location'] = opening_location.choose(day, forecast['rows'], first, history)
            # Include every quoted stock in the universe. Tomorrow's list is not known yet.
            history.append((day, {c: opening_location.observation(day, bar, market[c].get(model.TARGET))
                                  for c, bar in first.items()}))
        for trial, (names, forecast) in zip(trials.values(), predictions, strict=True):
            trial.history.close(day, names, first, market, forecast)
            trial.cohorts = trial.scanner.scan(day, market)
        prior = _references(market)
        previous = day
    return {mode: trial.report(codes) for mode, trial in trials.items()}


def replay(sessions, codes, *, estimate_volume=False, location=False):
    return compare(sessions, codes, modes=(estimate_volume,), location=location)[estimate_volume]
