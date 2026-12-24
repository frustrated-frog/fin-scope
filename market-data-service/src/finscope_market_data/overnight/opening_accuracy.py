"""Walk forward on the original lists. Short warm-ups are isolated from live and regular replays."""
from finscope_market_data.overnight import opening_activity, opening_direction, opening_review, opening_update
from finscope_market_data.overnight import opening_flat, opening_window
from finscope_market_data.overnight.tail_selection import MIN_PEERS

RESEARCH_MINIMUM_DAYS = 10


def evaluate(db, through, archive, count=30):
    windows, skipped = [], []
    for day in opening_review.sessions(through, count, True):
        priors = opening_direction.HorizonInputs()
        groups = opening_window.cohorts(db, day, priors=priors)
        names = opening_window.codes(groups)
        if len(names) < MIN_PEERS:
            skipped.append({'day': day, 'reason': 'NO_COHORT'})
            continue
        holdout = opening_window.calibration(db, day, minimum_days=RESEARCH_MINIMUM_DAYS, priors=priors)
        baseline = opening_window.fit_cohort(db, day, names, holdout, priors, opening_update.history(db, names, day),
                                             minimum_days=RESEARCH_MINIMUM_DAYS)
        model = opening_activity.fit(db, holdout, names, day, baseline)
        if not model:
            skipped.append({'day': day, 'reason': 'SHORT'})
            continue
        quotes = {}
        for code in names:
            bar = opening_update.archived_open(db, code, day)
            if not bar:
                continue
            previous = opening_direction.predict(baseline, bar)
            quotes[code] = {'bar': bar.model_dump(mode='json'), 'cohortProbability': previous,
                            'activityProbability': opening_activity.predict(model, code, bar, previous),
                            'activityFallback': code not in model['references']}
            if baseline.get('balance'):
                quotes[code].update(opening_direction.horizon_probabilities(baseline, code, bar))
                quotes[code]['balancedFallback'] = code not in baseline['balance']['references']
                if baseline.get('confirmation'):
                    quotes[code]['confirmedFallback'] = code not in baseline['confirmation']['references']
                if baseline.get('fusion'):
                    quotes[code]['fusedFallback'] = code not in baseline['fusion']['paired']
                if baseline.get('rebound'):
                    position = opening_direction.rebound_input(baseline['rebound'], bar)
                    quotes[code]['reboundFallback'] = position is None
                if baseline.get('persistence'):
                    quotes[code]['persistenceFallback'] = code not in baseline['persistence']['references']
                if baseline.get('gap'):
                    quotes[code]['gapFallback'] = code not in baseline['gap']['references']
                if opening_direction.FLAT in quotes[code]:
                    quotes[code]['flatFallback'] = opening_flat.flat_risk(baseline['flat'], bar) is None
            typical = model.get('typical')
            if typical:
                quotes[code].update(typicalProbability=opening_activity.predict_typical(typical, code, bar, previous),
                                    typicalFallback=code not in typical['references'])
        archive.append({'day': day, 'baseline': baseline, 'model': model, 'quotes': quotes})
        for cutoff, group in groups.items():
            rows = []
            for candidate in group['rows']:
                quote = quotes.get(candidate['code'])
                if not quote:
                    rows.append({**candidate, 'status': 'NO_QUOTE'})
                    continue
                row = {**candidate, **quote, 'close': quote['bar']['close'], 'status': 'PENDING'}
                rows.append(opening_review.settle(db, day, group['costBps'], row, through))
            windows.append({'cutoff': cutoff, 'costBps': group['costBps'], 'day': day,
                            'trainingDays': baseline['days'], 'rows': rows})
    groups = []
    for cutoff, cost in sorted({(w['cutoff'], w['costBps']) for w in windows}):
        same = [w for w in windows if w['cutoff'] == cutoff and w['costBps'] == cost]
        full = [w for w in same if w['trainingDays'] == opening_update.CALIBRATION_DAYS]
        groups.append({'cutoff': cutoff, 'costBps': cost, 'windows': same, 'combined': opening_review.accuracy(same),
                       'fullHistory': opening_review.accuracy(full), 'recent': opening_review.accuracy(same[:5])})
    full = [w for w in windows if w['trainingDays'] == opening_update.CALIBRATION_DAYS]
    return {'origin': 'RESEARCH_REPLAY', 'through': through.isoformat(), 'minimumDays': RESEARCH_MINIMUM_DAYS,
            'groups': groups, 'skipped': skipped,
            'fusedByStock': opening_review.by_stock(full, opening_direction.FUSED),
            'includingShortHistory': opening_review.by_stock(windows, opening_direction.FUSED),
            'reboundByStock': opening_review.by_stock(full, opening_direction.REBOUND),
            'reboundIncludingShortHistory': opening_review.by_stock(windows, opening_direction.REBOUND),
            'persistenceByStock': opening_review.by_stock(full, opening_direction.PERSISTENCE),
            'persistenceIncludingShortHistory': opening_review.by_stock(windows, opening_direction.PERSISTENCE),
            'gapByStock': opening_review.by_stock(full, opening_direction.GAP),
            'gapIncludingShortHistory': opening_review.by_stock(windows, opening_direction.GAP),
            'flatByStock': opening_review.by_stock(full, opening_direction.FLAT),
            'flatIncludingShortHistory': opening_review.by_stock(windows, opening_direction.FLAT)}
