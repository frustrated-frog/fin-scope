"""Freeze a same-size liquidity alternative using only the primary scan."""
from datetime import datetime
import hashlib
import json

from finscope_market_data.discovery.daily_matrix import number
from finscope_market_data.overnight.scan_path import checked_scan

VERSION = 'overnight-pool-liquidity-v1'
EXPLORATION = 'BROAD_RESEARCH'
LANES = (EXPLORATION, 'PRICE_STRENGTH', 'MOMENTUM')


def passes_strength(row, source):
    # Absent broad eligibility in older archives is not proof of tradability.
    # Only the original strength rules can establish eligibility in those scans.
    reasons = row.get('ruleRejectionReasons')
    if row.get('broadEligible') is False:
        return False
    return reasons == [] or (source == 'TENCENT_LIVE' and reasons == ['MISSING_VOLUME_RATIO'])


def freeze(scan, day, slot):
    """Keep all original strength slots. Only reassign exploration, without another quote request."""
    candidates = scan['candidates']
    base = [r['instrumentCode'] for r in candidates]
    lanes = {r['instrumentCode']: r['selectionLane'] for r in candidates}
    observations = scan['observations']
    rows = {r['instrumentCode']: r for r in observations}
    if (not base or len(base) != len(lanes) or len(rows) != len(observations)
            or not all(lane in LANES for lane in lanes.values())
            or set(base) != {code for code, row in rows.items() if row['selected'] is True}):
        raise ValueError('候选名单与扫描明细不符')
    fixed = [c for c in base if lanes[c] != EXPLORATION]
    free = [c for c in base if lanes[c] == EXPLORATION]
    source = scan['sourceCode']
    eligible = []
    evidence = []
    for code, row in sorted(rows.items()):
        if (not isinstance(row['selected'], bool) or not isinstance(row['ruleRejectionReasons'], list)
                or not isinstance(row['rejectionReasons'], list) or (number(row['amount']) or 0) <= 0):
            raise ValueError('扫描明细不完整')
        evidence.append([code, row['quoteAt'], row['amount'], row['changePct'], row['rejectionReasons'],
                         row['ruleRejectionReasons'], row.get('broadEligible'), lanes.get(code)])
        if code not in fixed and passes_strength(row, source):
            eligible.append(code)
    eligible.sort(key=lambda c: (-rows[c]['amount'], c))
    picks = eligible[:len(free)]
    picks.extend(c for c in free if c not in picks)
    alternate = fixed + picks[:len(free)]
    raw = json.dumps([day, slot, source, base, evidence], allow_nan=False)
    return {'version': VERSION, 'fingerprint': hashlib.sha256(raw.encode()).hexdigest(),
            'base': base, 'alternate': alternate, 'exploration': len(free)}


def read_window(job, day, slot, through):
    """An incomplete or changed frozen trial must never reappear as a replay."""
    checked = checked_scan(job, day, slot)
    if (not checked or datetime.fromisoformat(checked['through']) > through
            or len(checked['rows']) != len(job['observations']) or job.get('poolTrialError')):
        return None
    trial = freeze(job, day, slot)
    forward = 'poolTrial' in job
    if forward and trial != job['poolTrial']:
        return None
    return {'day': day, 'cutoff': slot, 'source': checked['source'], 'snapshotAt': job['snapshotAt'], 'finishedAt': checked['through'],
            'explorers': [r['instrumentCode'] for r in job['candidates'] if r['selectionLane'] == EXPLORATION],
            'origin': 'FORWARD' if forward else 'REPLAY', 'trial': trial, 'rows': checked['rows']}
