"""Measure previous-close sensitivity of an existing scan. Never issue or replace a forecast."""
from collections import Counter, deque

from finscope_market_data.overnight import morning_scan_panel, morning_scan_replay
from finscope_market_data.overnight import opening_scan, opening_scan_replay
from finscope_market_data.overnight.return_distribution import digest
from finscope_market_data.overnight.tail_selection import CUTOFFS

HISTORY = 6  # The five close-to-close moves in direction_dataset require six previous closes.
HALF_TICK = .005 + 1e-8
MODES = ('price', 'volume')


def _anchors(market, daily):
    comparable, changes = set(), {}
    opening, different = set(), set()
    for code, bars in market.items():
        quote = daily.get(code)
        if not quote:
            continue
        first, last = bars.get('09:35'), bars.get('15:00')
        if first and first.amount > 0:
            opening.add(code)
            if abs(first.open - quote.open) > HALF_TICK:
                different.add(code)
        if last and last.amount > 0:
            comparable.add(code)
            if abs(last.close - quote.close) > HALF_TICK:
                changes[code] = quote.close
    totals = dict(closes=len(comparable), closeDifferences=len(changes),
                  opens=len(opening), openDifferences=len(different))
    return totals, comparable, changes


def _membership(original, alternative):
    slots, counts = {}, Counter(removed=0, added=0, orderOnly=0)
    for cut in CUTOFFS:
        before = [r['code'] for r in original[cut]]
        after = [r['code'] for r in alternative[cut]]
        lost, gained = set(before) - set(after), set(after) - set(before)
        if lost or gained:
            slots[cut] = dict(removed=sorted(lost), added=sorted(gained))
            counts.update(removed=len(lost), added=len(gained))
        elif before != after:
            counts['orderOnly'] += 1
    left, right = ({r['code']: cut for cut in CUTOFFS for r in scan[cut]} for scan in (original, alternative))
    counts.update(changedScans=len(slots), uniqueRemoved=len(left.keys() - right.keys()),
                  uniqueAdded=len(right.keys() - left.keys()),
                  changedSlot=sum(left[c] != right[c] for c in left.keys() & right.keys()))
    return slots, dict(counts)


def _exposure(frame, history, original):
    issued = {}
    selected = {cut: {r['code'] for r in original[cut]} for cut in CUTOFFS}
    for row in frame['issued']:
        code, cut = row['code'], row['cutoff']
        if cut not in CUTOFFS or cut <= issued.get(code, '') or code not in selected[cut]:
            raise ValueError('Invalid, duplicate or unordered forecast slot')
        issued[code] = cut
    names = {r['code']: r['cutoff'] for r in frame['latest']}
    if issued != names or len(names) != len(frame['latest']):
        raise ValueError('Unexpected final morning forecast list')
    compared, different = history[-1]
    complete = set.intersection(*(days for days, _ in history))
    changed = set.union(*(days for _, days in history))
    return dict(forecasts=len(names), prior=len(names.keys() & different), pastSix=len(names.keys() & changed),
                unknownPrior=len(names.keys() - compared), unknownSix=len(names.keys() - complete))


def _outcomes(frame, market, daily):
    checks = dict(observed=0, matched=0, openDifferences=0, labelChanges=0, tenOutside=0)
    for row in frame['latest']:
        code = row['code']
        bars = market.get(code, {})
        move = morning_scan_panel.opening_move(bars)
        actual = None if move is None else bool(move > 0)
        if row['price'] is not actual:
            raise ValueError('Morning price direction differs from archived minutes')
        if move is None:
            continue
        checks['observed'] += 1
        quote = daily.get(code)
        if not quote:
            continue
        checks['matched'] += 1
        ten = bars['10:00'].close
        checks['openDifferences'] += int(abs(bars['09:35'].open - quote.open) > HALF_TICK)
        checks['labelChanges'] += int((ten - quote.open > HALF_TICK) != row['price'])
        checks['tenOutside'] += int(ten > quote.high + HALF_TICK or ten < quote.low - HALF_TICK)
    return checks


def _summary(days):
    totals = Counter()
    for day in days:
        totals.update(day['counts'])
    return dict(days=days, total=dict(totals))


def _frames(report):
    source = report['source']
    dates, start = source['sessions'], report['warmup']
    primary = report['schedules'][0]
    if (report['version'] != morning_scan_replay.VERSION or report['origin'] != 'REPLAY'
            or primary['offset'] != 0 or not HISTORY <= start < len(dates) - 1
            or digest(report['lists']) != source['listsId']):
        raise ValueError('Incompatible morning replay or list fingerprint')
    frames = {m: primary['groups'][m]['days'] for m in MODES}
    for mode in MODES:
        if len(frames[mode]) != len(dates) - start - 1 or len(report['lists'][mode]) != len(dates) - 1:
            raise ValueError('Incomplete morning replay')
    return frames


def audit(report, tape, daily_quotes):
    """Compare membership by slot, then check the original issued rows once per signal and stock."""
    source, frames = report['source'], _frames(report)
    dates, start = source['sessions'], report['warmup']
    universe = opening_scan_replay.validate_universe(list(source['counts']))
    scanners = {m: opening_scan.HistoricalScan(m == 'volume') for m in MODES}
    originals = {m: opening_scan.HistoricalScan(m == 'volume') for m in MODES}
    history, totals = deque(maxlen=HISTORY), Counter()
    results = {m: [] for m in MODES}
    packages = {}
    contexts = report.get('marketShift', {}).get('contexts', {})
    if 'marketShift' in report and set(contexts) != set(dates[start:-1]):
        raise ValueError('Incomplete daily package references')
    for i, (expected, (day, market)) in enumerate(zip(dates, tape, strict=True)):
        if expected != day:
            raise ValueError('Unexpected anchor session')
        opening_scan_replay.validate_session(day, dates[i - 1] if i else None, market, universe)
        # Scanning only uses differences through yesterday. Today's daily file is still unopened.
        if i < len(dates) - 1:
            for mode, scanner in scanners.items():
                original = originals[mode].scan(day, market)
                if original != report['lists'][mode][i]:
                    raise ValueError('Original scan differs from archived candidates')
                alternative = scanner.scan(day, market)
                if i < start:
                    continue
                frame = frames[mode][i - start]
                if (frame['day'], frame['targetDay']) != (day, dates[i + 1]):
                    raise ValueError('Inconsistent signal or target session')
                slots, counts = _membership(original, alternative)
                counts.update(_exposure(frame, history, original))
                results[mode].append(dict(day=day, slots=slots, counts=counts))
        daily, fingerprint = daily_quotes(day)
        packages[day] = fingerprint
        if i + 1 < len(dates) and dates[i + 1] in contexts:
            context = contexts[dates[i + 1]]
            if context['previous'] != day or context['packageId'] != fingerprint:
                raise ValueError('Daily package differs from archived market input')
        counts, available, changes = _anchors(market, daily)
        totals.update(counts)
        history.append((available, set(changes)))
        for mode, scanner in scanners.items():
            # Only replace an existing mark. Never add a missing stock to the historical scan.
            if i < len(dates) - 1:
                scanner.previous.update(changes)
            if i > start:
                index = i - start - 1
                checks = _outcomes(frames[mode][index], market, daily)
                results[mode][index]['counts'].update(checks)
    modes = {m: _summary(rows) for m, rows in results.items()}
    return dict(origin='REPLAY', prospective=False, eligible=False, source=source, packages=packages,
                summary=dict(totals), modes=modes)
