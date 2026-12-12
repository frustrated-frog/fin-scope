"""Online weighting of independent decision-price probability estimates."""
import hashlib
import json
from math import exp
from statistics import fmean

from finscope_market_data.discovery.daily_matrix import number
from finscope_market_data.overnight.direction_dataset import TARGET

SOURCES = ('original', 'context', 'index', 'calibrated')
VERSION = 'overnight-direction-blend-v2'


def experts(direction):
    """Extract exactly the same bounded inputs from new jobs and frozen reports."""
    fresh = {row.get('group'): row for row in direction.get('freshModels') or [] if isinstance(row, dict)}
    candidates = {'original': direction, 'context': direction.get('challenger'),
                  'index': fresh.get('INDEX'), 'calibrated': fresh.get('CALIBRATED')}
    values = {}
    for key, item in candidates.items():
        if (not isinstance(item, dict) or item.get('target') != TARGET or item.get('selectedModel') == 'PRIOR'
                or item.get('assessmentStatus') == 'BASELINE_ONLY'):
            continue
        if key != 'original' and (item.get('status') != 'SHADOW' or not item.get('referenceAt')
                or not number(item.get('referencePrice'))
                or item.get('referenceAt') != direction.get('referenceAt')
                or item.get('referencePrice') != direction.get('referencePrice')):
            continue
        value = number(item.get('upProbability'))
        if value is not None and 0 <= value <= 1:
            values[key] = value
    return values


def blend(groups, live, minimum_days):
    # Compare each expert with a neutral forecast on exactly the observations it made.
    # Missing estimates earn no credit. One trading day has at most one unit of weight.
    skills = dict.fromkeys(SOURCES, 0.)
    evidence = []
    for group in groups:
        daily = [(r['reportId'], r['experts'], y, at) for r, y, at in group if r.get('experts')]
        if not daily:
            continue
        evidence.append(daily)
        for name in SOURCES:
            skills[name] += fmean(.25 - (votes.get(name, .5) - y) ** 2 for _, votes, y, _ in daily)
    info = {'version': VERSION, 'days': len(evidence), 'minimumDays': minimum_days,
            'samples': sum(map(len, evidence)),
            'through': max((v[3] for group in evidence for v in group), default=None),
            'fingerprint': hashlib.sha256(json.dumps(evidence, sort_keys=True, allow_nan=False).encode()).hexdigest()}
    if len(evidence) < minimum_days:
        return info
    weights = {name: exp(2 * score) for name, score in skills.items()}
    rows = []
    for r in live:
        votes = r.get('experts', {})
        if len(votes) < 2:
            rows.append({'code': r['code'], 'reportId': r['reportId'], 'calibrated': r['up'],
                         'sources': list(votes), 'fallback': True})
            continue
        # One neutral vote shrinks toward 50% if little evidence is available.
        mass = 1 + sum(weights[name] for name in votes)
        probability = (.5 + sum(weights[name] * p for name, p in votes.items())) / mass
        rows.append({'code': r['code'], 'reportId': r['reportId'], 'calibrated': probability,
                     'sources': list(votes)})
    return {**info, 'weights': weights, 'rows': rows}
