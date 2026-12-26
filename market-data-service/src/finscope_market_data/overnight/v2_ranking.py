"""Shadow net-return ranking and probability calibration on *previously published* outcomes."""
from datetime import datetime
import hashlib
import json
import logging
from statistics import fmean

import lightgbm as lgb
import numpy as np
from sklearn.linear_model import LogisticRegression

from finscope_market_data.overnight import (
    continuation_evidence, environment, loss_guard, morning_pool, morning_price_marks, return_distribution,
    scan_path, staged_forecast, tail_calibration, tail_selection,
)
from finscope_market_data.overnight.engine import TARGETS
from finscope_market_data.overnight.joint_learning import TREE_PARAMETERS, LOSS_THRESHOLD
from finscope_market_data.overnight.v2_evidence import DIRECTION, FAMILIES, observations, read_panel
from finscope_market_data.paper.classic_components import percentiles

logger = logging.getLogger(__name__)
VERSION = 'overnight-net-rank-v2.2'
MIN_DAYS = 8
MIN_PEERS = 6
PARAMS = {**TREE_PARAMETERS, 'n_estimators': 40, 'num_leaves': 5, 'min_child_samples': 18, 'n_jobs': 1}


def training_groups(panel, decision, target, cost):
    cutoff = decision.strftime('%H:%M')
    minimum = 1 if cutoff == '15:00' else MIN_PEERS
    groups = []
    for (day, stamp), rows in sorted(panel.items()):
        if stamp != cutoff or day >= str(decision.date()):
            continue
        group = []
        for row in rows:
            label = row['labels'].get(target)
            if (label and datetime.fromisoformat(label[0]) < decision and row['costBps'] == cost
                    and datetime.fromisoformat(row['availableAt']) < decision
                    and row.get('actionKnownAt', decision.isoformat()) >= decision.isoformat()):
                group.append((row, label[1], label[0]))
        if len(group) >= minimum:
            groups.append(sorted(group, key=lambda item: item[0]['code']))
    return groups[-60:]


def audit(groups):
    evidence = [(r['reportId'], r['features'], y, at) for group in groups for r, y, at in group]
    return {'days': len(groups), 'samples': len(evidence), 'minimumDays': MIN_DAYS,
            'through': max((e[3] for e in evidence), default=None),
            'fingerprint': hashlib.sha256(json.dumps(evidence, allow_nan=False).encode()).hexdigest()}


def calibrate(groups, live):
    info = audit(groups)
    if len(groups) < MIN_DAYS:
        return info
    def design(rows):
        return np.array([[(r['up'] - .5) * 10] for r in rows])
    train = [r for group in groups for r, _, _ in group]
    y = [value for group in groups for _, value, _ in group]
    if len(set(y)) < 2:
        return info
    # Give each date equal mass. Shrink a noisy fitted curve toward the frozen probability.
    weights = [1 / len(group) for group in groups for _ in group]
    model = LogisticRegression(C=.5).fit(design(train), y, sample_weight=weights)
    corrected = model.predict_proba(design(live))[:, 1]
    return {**info, 'rows': [{'code': r['code'], 'reportId': r['reportId'], 'original': r['up'],
                               'calibrated': float((r['up'] + p) / 2)} for r, p in zip(live, corrected)]}


def prior_forecasts(groups, target, live):
    """Evaluate families on identical stocks and days. Unseen families retain the coverage fallback."""
    options = [f for f in FAMILIES if any(f in r['forecasts'].get(target, {}) for r in live)]
    if len(options) < 2:
        return {'pairedDays': 0, 'scores': {}}
    comparable = []
    for group in groups:
        same = [(r['forecasts'].get(target, {}), y) for r, y, _ in group
                if all(f in r['forecasts'].get(target, {}) for f in options)]
        if len(same) >= 3:
            comparable.append(same)
    scores = {}
    if len(comparable) >= MIN_DAYS:
        for family in options:
            errors, returns = [], []
            for same in comparable:
                errors.append(fmean(abs(p[family] - y) for p, y in same))
                returns.append(fmean(y for _, y in sorted(same, key=lambda item: -item[0][family])[:3]))
            scores[family] = {'mae': fmean(errors), 'top3': fmean(returns)}
    coverage = {f: sum(f in r['forecasts'].get(target, {}) for r in live) for f in options}
    eligible = [f for f in scores if coverage[f] >= max(3, .8 * max(coverage.values()))]
    preferred = min(eligible, key=lambda f: scores[f]['mae'] - scores[f]['top3']) if eligible else None
    return {'pairedDays': len(comparable), 'scores': scores, 'preferred': preferred}


def rank_target(groups, target, live):
    info = {**audit(groups), **prior_forecasts(groups, target, live)}
    if len(groups) < MIN_DAYS or len(live) < 3:
        return info
    train = [r for group in groups for r, _, _ in group]
    x = np.asarray([r['features'] for r in train], dtype=float)
    test = np.asarray([r['features'] for r in live], dtype=float)
    y = np.asarray([value for group in groups for _, value, _ in group])
    sizes = [len(group) for group in groups]
    relevance = []
    for group in groups:
        values = np.array([value for _, value, _ in group])
        # Ties receive the same relevance. Clip the bucket, never the realized evaluation return.
        relevance.extend(np.minimum(4, np.searchsorted(np.sort(values), values) * 5 // len(values)))
    if len(set(relevance)) < 2:
        return info
    weights = np.repeat(len(y) / (np.array(sizes) * len(sizes)), sizes)
    ranker = lgb.LGBMRanker(**PARAMS, objective='lambdarank', label_gain=[0, 1, 2, 3, 4],
                            lambdarank_truncation_level=3).fit(x, relevance, group=sizes, sample_weight=weights)
    scores = ranker.booster_.predict(test, num_threads=1)
    estimates = lgb.LGBMRegressor(**PARAMS).fit(x, y, sample_weight=weights).booster_.predict(test, num_threads=1)
    risk = y <= LOSS_THRESHOLD
    probabilities = [None] * len(live)
    if min(risk.sum(), (~risk).sum()) >= 10:
        model = lgb.LGBMClassifier(**PARAMS).fit(x, risk, sample_weight=weights)
        probabilities = model.booster_.predict(test, num_threads=1).tolist()
    rows = [{'code': row['code'], 'reportId': row['reportId'], 'score': float(score),
             'expected': float(net), 'lossProbability': p}
            for row, score, net, p in zip(live, scores, estimates, probabilities)]
    if info.get('preferred'):
        for row, original in zip(rows, live):
            row['referenceEstimate'] = original['forecasts'].get(target, {}).get(info['preferred'])
    if target == '10:00':
        # Separate follow-up after the initial replay. Missing probabilities are neutral, never zero risk.
        gain = percentiles({r['code']: r['up'] for r in live if not r.get('priorOnly')})
        safety = percentiles({r['code']: -r['downside'] for r in live if r.get('downside') is not None})
        if min(len(gain), len(safety)) >= 3:
            for r in rows:
                r['riskScore'] = (gain.get(r['code'], .5) + safety.get(r['code'], .5)) / 2
    return {**info, 'rows': sorted(rows, key=lambda r: (-r['score'], r['code']))}


def study(panel, decision, live, cost):
    result = {'version': VERSION, 'asOf': decision.isoformat(), 'costBps': cost,
              'lossThreshold': LOSS_THRESHOLD, 'count': len(live), 'targets': {}}
    if not live:
        return result
    training = {DIRECTION: training_groups(panel, decision, DIRECTION, cost)}
    result['direction'] = calibrate(training[DIRECTION], live)
    if decision.strftime('%H:%M') != '15:00':
        for target in TARGETS:
            training[target] = training_groups(panel, decision, target, cost)
            result['targets'][target] = rank_target(training[target], target, live)
    try:
        returns = training if decision.strftime('%H:%M') != '15:00' else {
            target: training_groups(panel, decision, target, cost) for target in TARGETS}
        result['distribution'] = return_distribution.predict(returns, decision, live, cost, MIN_DAYS, audit)
    except Exception as error:
        logger.exception('Net distribution unavailable at %s', decision)
        result['distributionError'] = type(error).__name__
    if decision.strftime('%H:%M') in tail_selection.CUTOFFS:
        try:
            calibration = tail_calibration.predict(training[tail_selection.TARGET], decision, live, cost)
            if calibration:
                result['tailCalibration'] = calibration
        except Exception as error:
            logger.exception('Tail calibration unavailable at %s', decision)
            result['tailCalibrationError'] = type(error).__name__
    if 'distribution' in result and decision.strftime('%H:%M') in tail_selection.CUTOFFS:
        try:
            selection = tail_selection.predict(training[tail_selection.TARGET], live, result)
            if selection:
                result['selection'] = selection
        except Exception as error:
            logger.exception('Tail selection unavailable at %s', decision)
            result['selectionError'] = type(error).__name__
    if 'distribution' in result:
        try:
            result['lossGuard'] = loss_guard.predict(returns[loss_guard.TARGET], live, result['distribution'], MIN_DAYS)
        except Exception as error:
            logger.exception('Loss classifier unavailable at %s', decision)
            result['lossGuardError'] = type(error).__name__
    try:
        result['staged'] = staged_forecast.predict(training, decision, live, MIN_DAYS, MIN_PEERS)
    except Exception as error:
        logger.exception('Staged forecasts unavailable at %s', decision)
        result['stagedError'] = type(error).__name__
    try:
        if live[0].get('environmentError'):
            result['environmentError'] = live[0]['environmentError']
        else:
            context = environment.predict(training, decision, live, cost, MIN_DAYS, MIN_PEERS)
            if context:
                result['environment'] = context
    except Exception as error:
        logger.exception('Market and industry comparison unavailable at %s', decision)
        result['environmentError'] = type(error).__name__
    if decision.strftime('%H:%M') == scan_path.CUTOFF and any('pathReason' in r or 'path' in r for r in live):
        try:
            path = scan_path.predict(training, decision, live, cost, MIN_DAYS, MIN_PEERS)
            if path:
                result['scanPath'] = path
        except Exception as error:
            logger.exception('Scan path estimates unavailable at %s', decision)
            result['scanPathError'] = type(error).__name__
    return result


def forward_study(store, decision, candidates, results, cost):
    cutoff = decision.strftime('%H:%M')
    live = observations(candidates, results, cutoff)
    if not live:
        return None
    with store.connect() as db:
        db.execute('BEGIN')
        panel = read_panel(db, decision, cutoff)
        windows = {**panel, (str(decision.date()), cutoff): live}
        try:
            staged_forecast.enrich(db, windows)
        except Exception as error:
            logger.exception('Staged context unavailable at %s', decision)
            panel_error = type(error).__name__
        else:
            panel_error = None
        path_error = panel_error
        if cutoff == scan_path.CUTOFF and not panel_error:
            try:
                scan_path.enrich(db, windows)
            except Exception as error:
                logger.exception('Scan evidence unavailable at %s', decision)
                path_error = type(error).__name__
    result = study(panel, decision, live, cost)
    if path_error and cutoff == scan_path.CUTOFF:
        result.pop('scanPath', None)
        result['scanPathError'] = path_error
    try:
        with store.connect() as db:
            extra = continuation_evidence.predict(db, decision, live, cost, experiments=result)
        if extra:
            result['continuation'] = extra
    except Exception as error:
        logger.exception('Continuation forecasts unavailable at %s', decision)
        result['continuationError'] = type(error).__name__
    if result.get('morningMove'):
        try:
            result['morningPool'] = morning_pool.freeze(result['morningMove'])
            result['morningPriceVersion'] = morning_price_marks.VERSION
        except Exception as error:
            logger.exception('Morning probability comparison unavailable at %s', decision)
            result['morningPoolError'] = type(error).__name__
    if panel_error:
        result.pop('lossGuard', None)
        result['lossGuardError'] = panel_error
        result.pop('environment', None)
        result['environmentError'] = panel_error
        result.pop('staged', None)
        result['stagedError'] = panel_error
    return result
