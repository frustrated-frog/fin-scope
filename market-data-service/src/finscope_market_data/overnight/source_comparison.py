"""Two equal-size lists share one frozen forecast per security and exit."""
from collections import defaultdict
from datetime import datetime, timedelta
import json
import logging

from finscope_market_data.discovery.daily_matrix import slices
from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight.engine import TARGETS
from finscope_market_data.overnight.pool_expansion import interleave
from finscope_market_data.overnight.horizon_forecasts import projections
from finscope_market_data.overnight.quant_factor_evaluation import paired_returns
from finscope_market_data.paper.classic_components import percentiles


logger = logging.getLogger(__name__)


def nominations(directory, decision):
    previous = previous_session(decision.date())
    try:
        sample = next(slices(directory, str(previous), str(previous), decision), None) if directory and previous else None
    except (OSError, ValueError, KeyError, TypeError):
        logger.exception('Could not read the published candidate universe')
        return {}
    if not sample:
        return {}
    members = {r['code']: r['values'] for r in sample['rows'] if r['code'].startswith(('60', '00', '30'))
               and all(r['values'].get(k) is not None for k in ('relative_momentum_20', 'volatility_20'))}
    momentum = percentiles({c: v['relative_momentum_20'] for c, v in members.items()})
    stability = percentiles({c: -v['volatility_20'] for c, v in members.items()})
    order = sorted(members, key=lambda c: (-(momentum[c] + stability[c]), c))
    return {c: {'poolDay': sample['day'], 'momentum': members[c]['relative_momentum_20'],
                'volatility': members[c]['volatility_20']} for c in order[:80]}


def compose(scan, nominated, observations):
    baseline = scan.get('candidates') or []
    original = {r['instrumentCode'] for r in baseline}
    eligible = {}
    for row in observations:
        code = row['instrumentCode']
        # Older snapshots do not record broad eligibility. Exclude ambiguous price bars in replay.
        tradable = row.get('broadEligible')
        if tradable is None:
            reasons = row.get('ruleRejectionReasons')
            tradable = reasons is not None and not set(reasons).intersection(
                {'LOW_LIQUIDITY', 'WEAK_OR_ONE_PRICE', 'CHANGE_OUTSIDE_RULE'})
        bare = code.split('.')[0]
        if bare in eligible and eligible[bare]['quoteAt'] > row['quoteAt']:
            continue
        if tradable and code not in original:
            eligible[bare] = row
        else:
            eligible.pop(bare, None)
    lanes = defaultdict(list)
    for bare, factors in nominated.items():
        if bare in eligible:
            lanes[factors.get('lane', 'LEGACY')].append(bare)
    extra = []
    for bare, _ in interleave(lanes):
        factors = nominated[bare]
        row = eligible[bare]
        extra.append({k: row[k] for k in ('instrumentCode', 'instrumentName', 'quoteAt')} |
                     {'selectionLane': 'QUANT_POOL', **factors})
    count = min(len(extra), max(1, len(baseline) // 3), len(baseline))
    return {'poolDay': next((r['poolDay'] for r in nominated.values()), None),
            'base': [r['instrumentCode'] for r in baseline],
            'expanded': [r['instrumentCode'] for r in baseline[:len(baseline)-count]] +
                        [r['instrumentCode'] for r in extra[:count]], 'extra': extra[:count]}


def ranked_arms(cohorts, by_code, names, target):
    """Use the exact same family choice for display and retrospective comparisons."""
    def scored(family, arm):
        values = []
        for code in cohorts[arm]:
            row = by_code.get(code, {})
            estimate = row.get('projections', {}).get(target, {}).get(family)
            if estimate is not None:
                values.append({'code': code, 'name': names.get(code), 'expected': estimate,
                               'reportId': row.get('reportId')})
        return sorted(values, key=lambda r: (-r['expected'], r['code']))
    # Both arms always use the same estimator family. Prefer common coverage, then daily inputs.
    options = []
    for family in ('DAILY_MINUTE', 'JOINT', 'LOCAL'):
        base, expanded = scored(family, 'base'), scored(family, 'expanded')
        options.append((min(len(base), len(expanded)), family, base, expanded))
    _, family, base, expanded = max(options, key=lambda option: (option[0], len(option[2])))
    return family, base, expanded


def comparison(cohorts, candidates, results, origin, db):
    names = {r['instrumentCode']: r.get('instrumentName') for r in candidates + cohorts['extra']}
    by_code = {r['instrumentCode']: r for r in results if r.get('evidenceKind') == 'FORWARD'}
    targets = {}
    for target in TARGETS:
        family, base, expanded = ranked_arms(cohorts, by_code, names, target)
        ranks = {}
        for side, ranked in (('baseRank', base), ('quantRank', expanded)):
            for i, row in enumerate(ranked[:3], 1):
                ranks.setdefault(row['code'], {'reportId': row['reportId'], 'baseRank': None, 'quantRank': None})[side] = i
        # Legacy windows lack contemporaneous forecasts for extra names. Their expanded result is unknown.
        complete = bool(cohorts['extra']) and all(c in by_code for c in set(cohorts['base'] + cohorts['expanded']))
        settled = paired_returns(db, ranks.values(), targets=(target,)).get(target) if origin == 'FORWARD' and complete else None
        targets[target] = {'family': family if base or expanded else None, 'base': base,
                           'expanded': expanded if origin != 'REPLAY' else [], 'settled': settled}
    return {**cohorts, 'origin': origin, 'targets': targets}


def enrich_archived(db, results):
    ids = [r['reportId'] for r in results if r.get('reportId') and 'projections' not in r]
    if not ids:
        return
    slots = ','.join('?' for _ in ids)
    data = {key: projections(json.loads(raw)) for key, raw in db.execute(
        f'SELECT id,payload FROM overnight_prediction WHERE id IN ({slots})', ids)}
    for row in results:
        if row.get('reportId') in data:
            row['projections'] = data[row['reportId']]


def on_time(job, decision, timestamp='finishedAt'):
    return (job.get('key') == f"{job['signalDate']}|TAIL|{job['cutoff']}" and job.get('snapshotAt')
            and job.get(timestamp) and datetime.fromisoformat(job['snapshotAt']) < decision
            and decision <= datetime.fromisoformat(job[timestamp]) < decision + timedelta(minutes=5))


def source_history(store, now):
    from statistics import fmean
    groups = defaultdict(list)
    with store.connect() as db:
        db.execute('BEGIN')
        rows = db.execute("""SELECT payload FROM overnight_automation_job WHERE key>=? AND key LIKE '%|TAIL|%'
            AND json_type(payload,'$.sourceCohorts')='object' ORDER BY key""", (str(now.date()-timedelta(days=27)),))
        for (raw,) in rows:
            job = json.loads(raw)
            decision = datetime.fromisoformat(f"{job['signalDate']}T{job['cutoff']}")
            if not on_time(job, decision):
                continue
            study = comparison(job['sourceCohorts'], job['candidates'], job['results'] + job['extraResults'], 'FORWARD', db)
            for target, value in study['targets'].items():
                groups[job['cutoff'], target, study.get('poolVersion', 'LEGACY')].append(value['settled'])
    result = []
    for (cutoff, target, version), outcomes in groups.items():
        paired = [o for o in outcomes if o]
        result.append({'cutoff': cutoff, 'target': target, 'poolVersion': version, 'windows': len(outcomes), 'paired': len(paired),
                       'base': fmean(o['base'] for o in paired) if paired else None,
                       'expanded': fmean(o['quant'] for o in paired) if paired else None})
    return result
