"""Walk-forward diagnostics on disjoint fixed lists, independent of production selection."""
from collections import defaultdict, deque
from datetime import datetime
from itertools import chain

from finscope_market_data.overnight import opening_activity, opening_archive, opening_ceiling, opening_flat_history
from finscope_market_data.overnight import opening_activity_shift, opening_liquidity, opening_supported
from finscope_market_data.overnight import opening_direction, opening_gap, opening_resolution, opening_shape, opening_update
from finscope_market_data.overnight.models import MinuteBar
from finscope_market_data.overnight.return_distribution import digest
from finscope_market_data.overnight.tail_selection import MIN_PEERS

VERSION = 'opening-transfer-v1'


def _prior_outcomes(earlier, current, codes):
    if (earlier['first'], earlier['last']) != (current['first'], current['last']):
        raise ValueError('Coverage comparison requires identical session ranges')
    opening_archive.check_archive(earlier, codes, None)
    outcomes = {}
    for window in earlier['windows']:
        bars = opening_archive.quotes(window, codes)
        for d, c, _, y in opening_archive.settle(window, bars):
            outcomes[d, c] = bars[c], y
    return outcomes


def _one_price(db, day, code, first):
    """Never splice a newer 10:00 print onto an earlier version of the opening bar."""
    stamp = f'{day}T{opening_update.TARGET}:00'
    rows = db.execute('SELECT payload FROM overnight_effective_minute WHERE code=? AND ended_at=?',
                      (code, stamp)).fetchall()
    if len(rows) != 1 or opening_update.archived_open(db, code, day) != first:
        return None
    bar = MinuteBar.model_validate_json(rows[0][0])
    if bar.ended_at.isoformat() != stamp or bar.high != bar.low or bar.amount <= 0:
        return None
    return {'day': day, 'code': code, 'firstId': digest(first.model_dump(mode='json')),
            'bar': bar.model_dump(mode='json')}


def price_return(evidence, day, code, first):
    bar = MinuteBar.model_validate(evidence['bar'])
    if (bar.ended_at != datetime.fromisoformat(f'{day}T{opening_update.TARGET}')
            or bar.high != bar.low or bar.amount <= 0 or evidence['day'] != day or evidence['code'] != code
            or digest(first.model_dump(mode='json')) != evidence['firstId']):
        raise ValueError('Invalid one-price supplement or changed first bar')
    return bar.close / first.close - 1


def _predict(day, bars, history, refs, typical, gap, fitted, resolution, *, prior_bars=None, activity_shift=False,
             liquidity_order=False, activity_quota=False, prior_dates=None):
    sample = list(chain.from_iterable(batch for _, batch in list(history)[-opening_update.CALIBRATION_DAYS:]))
    cohort = opening_direction.fit(sample, day)
    typical_fit = opening_activity.fit_typical(sample, typical, bars, day, cohort) if cohort else None
    shape = opening_shape.fit(sample, refs, typical, bars, day, cohort) if typical_fit else None
    calibration = shape.get('resolution') if shape else None
    if prior_bars is not None:
        dates = opening_flat_history.sessions(day) if prior_dates is None else prior_dates
        moves = ((d, c, prior_bars[c][d][1]) for c in bars for d in dates if d in prior_bars[c])
        flags = opening_flat_history.flags_on(dates, bars, moves)
    rows = []
    for code, bar in bars.items():
        prior = gap['references'].get(code)
        limits = opening_ceiling.band(code, prior[1]) if prior and (day, code) in refs else None
        pred = opening_update.predict(fitted, bar)
        blend = pred[opening_update.BLEND]
        row = {'code': code, 'probability': pred['probability'], 'blend': blend,
               'bounded': opening_ceiling.predict(limits, bar, blend), 'ceiling': opening_ceiling.at_ceiling(limits, bar)}
        if shape:
            score = opening_shape.score(shape, code, bar, limits)
            if score is not None:
                p = opening_direction.predict(cohort, bar)
                row.update(shapeScore=score, cohortProbability=p,
                           typicalProbability=opening_activity.predict_typical(typical_fit, code, bar, p))
        if resolution:
            if calibration:
                row['resolution'] = opening_resolution.predict(
                    calibration, row['probability'], bar, row.get(opening_shape.SCORE), limits)
            else:
                row.update(resolution=row['probability'], calibrationMissing=True)
            if prior_bars is not None:
                rate = calibration['prior']['flatRate'] if calibration else None
                trial = opening_flat_history.evaluate(flags[code], bar, limits, rate, row['resolution'])
                row['flatHistory'] = trial.pop(opening_flat_history.FIELD)
                row.update(trial)
                if activity_shift:
                    shape_score = row.get(opening_shape.SCORE) if calibration else None
                    row['activityShift'] = opening_activity_shift.predict(
                        row['flatHistory'], bar, shape_score, refs.get((day, code)), limits)
                    if liquidity_order:
                        row[opening_liquidity.SCORE] = opening_liquidity.score(
                            row['activityShift'], bar, shape_score, refs.get((day, code)),
                            prior[1] if prior else None, limits)
        rows.append(row)
    opening_shape.rank(rows)
    if liquidity_order:
        opening_liquidity.rank(rows)
    if activity_quota:
        opening_liquidity.rank_activity(rows)
    return rows


def predict_candidates(day, bars, history, refs, typical, gap, fitted, prior_bars, prior_dates):
    """Apply the fixed-list research rules to one changing cohort before seeing its exits."""
    rows = _predict(day, bars, history, refs, typical, gap, fitted, True, prior_bars=prior_bars,
                    activity_shift=True, liquidity_order=True, activity_quota=True, prior_dates=prior_dates)
    opening_supported.choose(rows)
    return rows


def replay(warmup, development, earlier, current, *later, db=None, marks=None, resolution=False, flat_history=False,
           activity_shift=False, liquidity_order=False, activity_quota=False, supported_direction=False):
    """Fit on a pinned chronological panel. Earlier coverage is only a scoring stratum."""
    if db is not None and marks is not None:
        raise ValueError('Choose one source of one-price evidence')
    activity_quota = activity_quota or supported_direction
    liquidity_order = liquidity_order or activity_quota
    activity_shift = activity_shift or liquidity_order
    flat_history = flat_history or activity_shift
    codes = sorted(warmup['codes'])
    universe = set(codes)
    prior = _prior_outcomes(earlier, current, codes) if earlier is not None else {}
    saved = {(r['day'], r['code']): r for r in marks or []}
    if len(saved) != len(marks or []):
        raise ValueError('Duplicate price evidence')
    history, raw = deque(), defaultdict(dict)
    refs, typical = {}, {}
    previous, periods, prices = None, [], []
    revisions = {'earlier': len(prior), 'changedOpening': 0, 'changedReturn': 0, 'changedSign': 0}
    for index, archive in enumerate([warmup, development, current, *later]):
        previous = opening_archive.check_archive(archive, codes, previous, warmup=index == 0)
        days = []
        for window in archive['windows']:
            day = window['day']
            bars = opening_archive.quotes(window, universe)
            for c in bars:
                ref, pair = opening_activity.reference(day, raw[c])
                if ref:
                    refs[day, c] = ref
                if pair:
                    typical[day, c] = pair
            fitted = opening_archive.fit(history, day) if index else None
            rows = []
            if fitted:
                # The archived gap contains only prior prices. Never use the archive's coefficients.
                gap = window.get('gap')
                if not opening_gap.valid(gap, day, universe, window['model']['trainingId']):
                    raise ValueError('Invalid previous session reference')
                rows = _predict(day, bars, history, refs, typical, gap, fitted, resolution or flat_history,
                                prior_bars=raw if flat_history else None, activity_shift=activity_shift,
                                liquidity_order=liquidity_order, activity_quota=activity_quota)
                if supported_direction:
                    opening_supported.choose(rows)
            # No target, revised membership or missing-price evidence enters the above ranking.
            batch = opening_archive.settle(window, bars)
            outcomes = {c: y for _, c, _, y in batch}
            for c, bar in bars.items():
                raw[c][day] = bar, outcomes.get(c)
            if len(batch) >= MIN_PEERS:
                history.append((day, batch))
            if not index:
                continue
            for row in rows:
                c = row['code']
                y = outcomes.get(c)
                row.update(move=y, priceMove=y)
                if index == 2 and earlier is not None:
                    key = day, c
                    row['known'] = key in prior
                    if y is not None and key in prior:
                        previous_bar, previous_y = prior.pop(key)
                        revisions['changedOpening'] += previous_bar != bars[c]
                        revisions['changedReturn'] += previous_y != y
                        revisions['changedSign'] += (previous_y > 0) != (y > 0)
                if y is None:
                    extra = _one_price(db, day, c, bars[c]) if db is not None else saved.pop((day, c), None)
                    if extra:
                        row['priceMove'] = price_return(extra, day, c, bars[c])
                        prices.append(extra)
            days.append({'day': day, 'quotes': len(bars), 'through': fitted['through'] if fitted else None,
                         'trainingId': fitted['trainingId'] if fitted else None, 'rows': rows})
        if index:
            periods.append({'first': archive['first'], 'last': archive['last'], 'skipped': archive['skipped'],
                            'days': days})
    if saved:
        raise ValueError('Price evidence does not correspond to a missing label')
    revisions['unmatched'] = len(prior)
    return {'codes': codes, 'revisions': revisions, 'prices': prices, 'periods': periods}
