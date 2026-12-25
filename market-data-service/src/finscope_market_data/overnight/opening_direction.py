"""Direction challenger fitted only on earlier, deduplicated original tail cohorts."""
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from statistics import fmean

import numpy as np
from sklearn.linear_model import LogisticRegression

from finscope_market_data.discovery.daily_matrix import number
from finscope_market_data.overnight import continuation, opening_ceiling, opening_flat, opening_gap
from finscope_market_data.overnight import opening_persistence, opening_update
from finscope_market_data.overnight.return_distribution import digest
from finscope_market_data.overnight.tail_selection import CUTOFFS, MIN_DAYS, MIN_PEERS

VERSION = 'opening-cohort-direction-v1'
BALANCED_VERSION = 'opening-balanced-direction-v1'
CONFIRMED_VERSION = 'opening-confirmed-direction-v1'
FUSED_VERSION = 'opening-dual-forecast-v1'
REBOUND_VERSION = 'opening-vwap-rebound-v1'
BASE = 'baseProbability'
COHORT = 'cohortProbability'
ACTIVITY = 'activityProbability'
TYPICAL = 'typicalProbability'
BALANCED = 'balancedProbability'
CONFIRMED = 'confirmedProbability'
FUSED = 'fusedProbability'
REBOUND = 'reboundProbability'
PERSISTENCE = 'persistenceProbability'
GAP = 'gapProbability'
FLAT = 'flatAdjustedProbability'
REFINEMENTS = (('balance', BALANCED), ('confirmation', CONFIRMED), ('fusion', FUSED),
               ('rebound', REBOUND), ('persistence', PERSISTENCE), ('gap', GAP), ('flat', FLAT))
VERSIONS = tuple(key for _, key in REFINEMENTS)
FIELDS = (BASE, COHORT, ACTIVITY, TYPICAL, *VERSIONS, opening_update.BLEND, opening_ceiling.FIELD)


@dataclass
class HorizonInputs:
    """Prior tail forecasts and first-bar measurements from earlier settled cohorts."""
    spreads: dict = field(default_factory=dict)
    curves: dict = field(default_factory=dict)
    mixed_spreads: dict = field(default_factory=dict)
    mixed_curves: dict = field(default_factory=dict)
    paired: set = field(default_factory=set)
    opening_positions: dict = field(default_factory=dict)

    def paired_codes(self, day):
        return sorted(code for session, code in self.paired if session == day)

    def collect(self, day, groups, prior):
        values, complete = defaultdict(list), defaultdict(list)
        mixed, curves = defaultdict(list), defaultdict(list)
        for cutoff, group in groups.items():
            if group['family'] != 'JOINT':
                continue
            reports = {r['reportId']: r['forecasts'] for r in prior[group['signalDate'], cutoff]}
            for row in group['rows']:
                forecasts = reports[row['reportId']]
                horizons = [forecasts.get(t, {}) for t in ('OPEN', opening_update.TARGET, 'CLOSE')]
                opening, target, close = [number(h.get('JOINT')) for h in horizons]
                if opening is None or target is None:
                    continue
                code = row['code']
                values[code].append(target - opening)
                if close is not None:
                    complete[code].append((target - opening, close - target))
                    # Never splice together forecasts from different reports or mix only
                    # one leg. On earlier single-source days training keeps the JOINT curve.
                    daily = [number(h.get('DAILY_MINUTE')) for h in horizons]
                    if None not in daily:
                        self.paired.add((day, code))
                        opening, target, close = [fmean(pair) for pair in zip((opening, target, close), daily)]
                    curves[code].append((target - opening, close - target))
                mixed[code].append(target - opening)
        for code, diffs in values.items():
            self.spreads[day, code] = fmean(diffs)
            self.mixed_spreads[day, code] = fmean(mixed[code])
        # Both legs must come from the same report. Average once per stock across cutoffs.
        for code, pairs in complete.items():
            self.curves[day, code] = [fmean(column) for column in zip(*pairs)]
            self.mixed_curves[day, code] = [fmean(column) for column in zip(*curves[code])]


def opening_position(bar):
    """Signed distance shared by the first bar's close and volume-weighted mean price."""
    if bar.volume is None or bar.volume <= 0 or bar.amount <= 0 or bar.high <= bar.low:
        return None
    vwap = bar.amount / bar.volume
    if not bar.low <= vwap <= bar.high:
        return None
    width = bar.high - bar.low
    close = (bar.close - bar.low) / width - .5
    mean = (vwap - bar.low) / width - .5
    if close * mean <= 0 or min(abs(close), abs(mean)) < 1.e-12:
        return 0.
    return min(close, mean) if close > 0 else max(close, mean)


def fit_balance(sample, day, spreads, cohort_id, version):
    # Estimate only the incremental slope. A missing measurement contributes no log-odds.
    rows = [(d, c, spreads[d, c], y > 0) for d, c, _, y in sample if (d, c) in spreads]
    if len({r[0] for r in rows}) < MIN_DAYS or len({r[3] for r in rows}) < 2:
        return None
    days, _, x, up = map(np.asarray, zip(*rows))
    weights = continuation.weights(days)
    center = np.average(x, axis=0, weights=weights)
    spread = np.sqrt(np.average((x - center) ** 2, axis=0, weights=weights))
    if np.any(spread < 1.e-8):
        return None
    model = {'version': version, 'trainingId': digest(rows), 'cohortId': cohort_id,
             'center': center.tolist(), 'spread': spread.tolist(), 'days': len(set(days)), 'samples': len(rows),
             'references': {c: value for (d, c), value in spreads.items() if d == day}}
    z = continuation.scale(x, model).reshape(len(rows), -1)
    fit = LogisticRegression(C=.12, fit_intercept=False, max_iter=200).fit(z, up, sample_weight=weights)
    model['coef'] = fit.coef_[0].tolist() if x.ndim == 2 else float(fit.coef_[0, 0])
    return model


def fit_rebound(sample, day, positions, cohort_id):
    # Use only the opening bars actually paired with earlier original-list settlements.
    prior = {(d, c): positions[d, c] for d, c, _, _ in sample if d < day and (d, c) in positions}
    counts = Counter(d for d, _ in prior)
    usable = {key: value for key, value in prior.items() if counts[key[0]] >= MIN_PEERS}
    model = fit_balance(sample, day, usable, cohort_id, REBOUND_VERSION)
    if not model:
        # Explicitly freeze a fallback on short histories so that difficult days stay in the audit.
        return {'version': REBOUND_VERSION, 'cohortId': cohort_id, 'status': 'INSUFFICIENT',
                'days': len({d for d, _ in usable}), 'samples': len(usable),
                'trainingId': digest(sorted(usable.items()))}
    # Contradictory history disables the correction. Never invert the hypothesis.
    model.update(status='FITTED', coef=min(0., model['coef']))
    return model


def valid_rebound(model, cohort_id):
    if model.get('version') != REBOUND_VERSION or model.get('cohortId') != cohort_id:
        return False
    if model.get('status') == 'INSUFFICIENT':
        return 'coef' not in model
    return (model.get('status') == 'FITTED' and model.get('days', 0) >= MIN_DAYS
            and model.get('spread', 0) > 0 and model.get('coef', 1) <= 0)


def rebound_input(model, bar):
    return opening_position(bar) if model['status'] == 'FITTED' else None


def fit(holdout, day, *, minimum_days=opening_update.CALIBRATION_DAYS, priors=None, history=None):
    rows = sorted(row for row in holdout if row[0] < day)
    if len({r[:2] for r in rows}) != len(rows):
        raise ValueError('Duplicate cohort direction sample')
    counts = Counter(row[0] for row in rows)
    dates = sorted(d for d, count in counts.items() if count >= MIN_PEERS)
    if len(dates) < minimum_days:
        return None
    dates = dates[-opening_update.CALIBRATION_DAYS:]
    sample = [(d, code, x[:5], move) for d, code, x, move in rows if d in dates]
    days, _, features, moves = map(np.asarray, zip(*sample))
    up = moves > 0
    if len(np.unique(up)) != 2:
        return None
    weights = continuation.weights(days)
    center = np.average(features, axis=0, weights=weights)
    spread = np.sqrt(np.average((features - center) ** 2, axis=0, weights=weights))
    model = {'version': VERSION, 'start': dates[0], 'through': dates[-1], 'days': len(dates),
             'samples': len(sample), 'trainingId': digest(sample),
             'center': center.tolist(), 'spread': np.maximum(spread, 1.e-8).tolist()}
    # Only the five first-bar measurements. Shrink the noisy market level towards even odds.
    direction = LogisticRegression(C=.12, max_iter=200).fit(
        continuation.scale(features, model), up, sample_weight=weights)
    model.update(coef=direction.coef_[0].tolist(), bias=float(direction.intercept_[0]) / 3)
    if priors and priors.spreads:
        balance = fit_balance(sample, day, priors.spreads, model['trainingId'], BALANCED_VERSION)
        if balance:
            model['balance'] = balance
            confirmation = fit_balance(sample, day, priors.curves, model['trainingId'], CONFIRMED_VERSION)
            if confirmation:
                model['confirmation'] = confirmation
                spread = fit_balance(sample, day, priors.mixed_spreads, model['trainingId'], FUSED_VERSION)
                curve = fit_balance(sample, day, priors.mixed_curves, model['trainingId'], FUSED_VERSION)
                if spread and curve:
                    model['fusion'] = {'spread': spread, 'curve': curve, 'paired': priors.paired_codes(day)}
    if 'fusion' in model:
        model['rebound'] = fit_rebound(sample, day, priors.opening_positions, model['trainingId'])
        if history is not None:
            model['persistence'] = opening_persistence.fit(history, day, model['trainingId'])
            model['flat'] = opening_flat.fit(sample, model['trainingId'])
    return model


def opening_score(model, bar):
    z = continuation.scale(np.asarray(opening_update.features(bar)[:5]), model)
    return z @ model['coef']


def predict(model, bar):
    return float(.5 + .5 * np.tanh((opening_score(model, bar) + model['bias']) / 2))


def horizon_probabilities(model, code, bar):
    # Center the opening score at even odds. Do not carry forward the recent market's
    # proportion of down days as an intercept common to all of today's candidates.
    opening = opening_score(model, bar)
    score = opening
    balance = model['balance']
    prior = balance['references'].get(code)
    if prior is not None:
        score += balance['coef'] * continuation.scale(prior, balance)
    result = {BALANCED: float(.5 + .5 * np.tanh(score / 2))}
    confirmation = model.get('confirmation')
    if not confirmation:
        return result
    curve = confirmation['references'].get(code)
    if curve is not None:
        z = continuation.scale(np.asarray(curve), confirmation)
        # A second estimate may veto a bullish call, never introduce a new one.
        score = min(score, opening + z @ confirmation['coef'])
    result[CONFIRMED] = float(.5 + .5 * np.tanh(score / 2))
    fusion = model.get('fusion')
    if not fusion:
        return result
    # Require a complete pair today. Missing daily inputs retain the prior call.
    if code in fusion['paired']:
        spread, curve = fusion['spread'], fusion['curve']
        x = continuation.scale(spread['references'][code], spread)
        z = continuation.scale(np.asarray(curve['references'][code]), curve)
        score = min(score, opening + x * spread['coef'], opening + z @ curve['coef'])
    result[FUSED] = float(.5 + .5 * np.tanh(score / 2))
    rebound = model.get('rebound')
    if rebound:
        position = rebound_input(rebound, bar)
        result[REBOUND] = result[FUSED]
        if position is not None and position < 0:
            delta = max(0., rebound['coef'] * continuation.scale(position, rebound))
            score += delta
            result[REBOUND] = float(.5 + .5 * np.tanh(score / 2))
    if not rebound or not model.get('persistence'):
        return result
    score += opening_persistence.adjustment(model['persistence'], code)
    result[PERSISTENCE] = float(.5 + .5 * np.tanh(score / 2))
    if model.get('gap'):
        score += opening_gap.adjustment(model['gap'], code, bar)
        result[GAP] = float(.5 + .5 * np.tanh(score / 2))
        if model.get('flat'):
            result[FLAT] = opening_flat.predict(model['flat'], bar, result[GAP])
    return result


def available_fields(cohort, activity, base=None):
    fields = [BASE, COHORT, ACTIVITY]
    if base and base.get('moveBlendVersion') == opening_update.BLEND_VERSION:
        fields.append(opening_update.BLEND)
        if activity.get('ceiling'):
            fields.append(opening_ceiling.FIELD)
    if activity.get('typical'):
        fields.append(TYPICAL)
    for key, probability in REFINEMENTS:
        if not cohort.get(key):
            break
        fields.append(probability)
    return fields


def select(observations, day, *, by_cutoff=None, fields=(BASE, COHORT, ACTIVITY)):
    """Select once before taking quotes, using only paired, verified forward observations."""
    batches = defaultdict(dict)
    for session, code, actual, probabilities in observations:
        if session >= day:
            continue
        if code in batches[session]:
            raise ValueError('Duplicate forward direction observation')
        batches[session][code] = (actual > 0, probabilities)
    dates = sorted(d for d, rows in batches.items() if len(rows) >= MIN_PEERS)[-opening_update.CALIBRATION_DAYS:]
    rows = [list(batches[d].values()) for d in dates]
    n = sum(map(len, rows))
    up = sum(actual for batch in rows for actual, _ in batch)
    result = {'field': BASE, 'days': len(dates), 'samples': n, 'through': dates[-1] if dates else None,
              'constantCorrect': max(up, n - up), 'evidenceId': digest({d: batches[d] for d in dates})}
    if len(dates) < MIN_DAYS:
        return result
    scores = {}
    correct = {}
    for key in fields:
        # Never infer missing scores on plans frozen before a model was introduced.
        if key not in (BASE, COHORT, ACTIVITY) and any(key not in p for batch in rows for _, p in batch):
            continue
        correct[key] = [sum((p[key] > .5) == actual for actual, p in batch) for batch in rows]
        gains = [v - b for v, b in zip(correct[key], correct[BASE])]
        scores[key] = {'correct': sum(correct[key]), 'withoutBest': sum(gains) - max(gains),
                       'dailyAccuracy': fmean(v / len(batch) for v, batch in zip(correct[key], rows)),
                       'brier': fmean(fmean((p[key] - actual) ** 2 for actual, p in batch) for batch in rows)}
    result['scores'] = scores
    base = scores[BASE]
    per_cutoff = {}
    for cutoff, records in (by_cutoff or {}).items():
        paired = [(d, c, move, p) for d, c, move, p in records if d in dates]
        if not paired:
            continue
        hits = {key: sum((p[key] > .5) == (move > 0) for _, _, move, p in paired)
                for key in scores if all(key in p for _, _, _, p in paired)}
        per_cutoff[cutoff] = {'samples': len(paired), 'correct': hits, 'evidenceId': digest(paired)}
    result['byCutoff'] = per_cutoff

    def improves(candidate, previous, metric):
        # Do not switch on the strength of one day's avoided false alarms.
        if candidate not in scores or previous not in scores:
            return False
        gains = [a - b for a, b in zip(correct[candidate], correct[previous])]
        scores[candidate][metric] = sum(gains) - max(gains)
        return (scores[candidate][metric] > 0 and scores[candidate]['brier'] < scores[previous]['brier']
                and all(previous in s['correct'] and s['correct'].get(candidate, -1) >= s['correct'][previous]
                        for s in per_cutoff.values()))

    # Each refinement must beat every predecessor, even when a predecessor never became primary.
    improved = {key: all(improves(key, earlier, 'withoutBestVs' + earlier.removesuffix('Probability').capitalize())
                         for earlier in reversed(VERSIONS[:i])) for i, key in enumerate(VERSIONS)}
    improved[opening_ceiling.FIELD] = improves(opening_ceiling.FIELD, opening_update.BLEND, 'withoutBestVsBlend')
    for candidate, previous in ((FLAT, GAP), (opening_update.BLEND, BASE),
                                (opening_ceiling.FIELD, opening_update.BLEND)):
        if candidate not in scores or previous not in scores:
            continue
        same = [opening_flat.same_count_correct((code, p[previous], p[candidate], up)
                                                 for code, (up, p) in batches[d].items()) for d in dates]
        gains = [a - b for a, b in zip(correct[candidate], same)]
        scores[candidate].update(sameCountCorrect=sum(same), withoutBestVsSameCount=sum(gains) - max(gains))
        improved[candidate] = improved.get(candidate, True) and scores[candidate]['withoutBestVsSameCount'] > 0
    for key in (opening_update.BLEND, opening_ceiling.FIELD):
        if key not in scores:
            continue
        # A candidate intended to recover missed rises must gain actual hits on paired days.
        extra_hits = sum((p[key] > .5) - (p[BASE] > .5) for batch in rows for up, p in batch if up)
        scores[key]['extraHits'] = extra_hits
        improved[key] = improved[key] and extra_hits > 0 and all(c in per_cutoff for c in CUTOFFS)
        if key == opening_ceiling.FIELD and improved[key]:
            lost = sum(p[key] <= .5 < p[opening_update.BLEND] for batch in rows for up, p in batch if up)
            scores[key]['lostHits'] = lost
            improved[key] = lost == 0
    # One quote and one forecast per stock. A win on one list cannot cover a loss on the other.
    eligible = [key for key, score in scores.items()
                if score['withoutBest'] > 0 and score['correct'] > result['constantCorrect']
                and score['dailyAccuracy'] > base['dailyAccuracy'] and score['brier'] < base['brier']
                and all(s['correct'].get(key, -1) >= s['correct'][BASE] for s in per_cutoff.values())
                and improved.get(key, True)]
    if eligible:
        result['field'] = max(eligible, key=lambda k: (scores[k]['correct'], -scores[k]['brier']))
    return result


def rank(rows, *, level_only=False):
    """Fix both shortlists from the same quotes, before looking at settlement or exclusions."""
    paired = [r for r in rows if 'cohortProbability' in r and 'probability' in r]
    if len(paired) < MIN_PEERS:
        return
    for field, key in (('probability', 'baseRank'), ('cohortProbability', 'cohortRank')):
        if field == 'probability' and level_only:
            continue
        # Stable sort preserves original list order on exact ties.
        ordered = sorted(paired, key=lambda r: -r[field])
        for i, row in enumerate(ordered[:len(paired) // 4], 1):
            row[key] = i
