"""Compare the same holdings at the first published close. Never backfill forward predictions."""
from collections import Counter, defaultdict
import json
from statistics import fmean

from finscope_market_data.discovery.daily_matrix import number
from finscope_market_data.overnight import holding_direction as model, v2_evidence


def first_close(db, report, stamp, actual):
    record = db.execute('SELECT payload FROM overnight_outcome WHERE prediction_id=? AND observed_at=?',
                        (report['id'], stamp)).fetchone()
    close = json.loads(record[0]).get('closeDirection') or {}
    price = number(close.get('targetClose'))
    return (close.get('status') == 'SETTLED' and price is not None and price > 0
            and close.get('referenceAt') == report['dataThrough']
            and close.get('referencePrice') == report['referencePrice']
            and close.get('exitAt') == report['targetDate'] + 'T15:00:00'
            and (price > report['referencePrice']) == actual)


def summarize(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row['day']].append(row)
    if not rows:
        return {'days': 0, 'samples': 0}

    def hit(row, field):
        return (row[field] >= .5) == row['actualUp']

    def score(field):
        return {'correct': sum(hit(r, field) for r in rows),
                'hits': sum(r[field] >= .5 and r['actualUp'] for r in rows),
                'misses': sum(r[field] < .5 and r['actualUp'] for r in rows),
                'falseAlarms': sum(r[field] >= .5 and not r['actualUp'] for r in rows),
                'brier': fmean((r[field] - r['actualUp']) ** 2 for r in rows),
                'dailyAccuracy': fmean(fmean(hit(r, field) for r in batch) for batch in groups.values())}

    gains = {day: sum(hit(r, 'upProbability') - hit(r, 'incumbentProbability') for r in batch)
             for day, batch in groups.items()}
    return {'days': len(groups), 'samples': len(rows), 'allDownCorrect': sum(not r['actualUp'] for r in rows),
            'allUpCorrect': sum(r['actualUp'] for r in rows), 'dailyGains': gains,
            'gainWithoutBest': sum(gains.values()) - max(gains.values()) if len(gains) > 1 else None,
            'original': score('incumbentProbability'), 'candidate': score('upProbability')}


def evaluate(db, through, *, replay=False):
    evidence, skipped = [], Counter()
    panel = v2_evidence.read_panel(db, through, cutoff='15:00')
    for (day, _), group in sorted(panel.items()):
        for row in group:
            if row['priorOnly']:
                skipped['PRIOR'] += 1
                continue
            raw = db.execute('SELECT payload FROM overnight_prediction WHERE id=?', (row['reportId'],)).fetchone()
            report = json.loads(raw[0])
            frozen = report.get(model.KEY)
            if not replay and not frozen:
                skipped['NOT_FROZEN'] += 1
                continue
            try:
                forecast = model.predict(report)
            except (KeyError, TypeError, ValueError, ArithmeticError):
                forecast = None
            if not forecast or (not replay and forecast != frozen):
                skipped['INVALID_FORECAST'] += 1
                continue
            if row.get('actionKnownAt'):
                skipped['EX_DATE'] += 1
                continue
            result = row['labels'].get(v2_evidence.DIRECTION)
            if not result:
                skipped['PENDING'] += 1
                continue
            stamp, up = result
            if not first_close(db, report, stamp, bool(up)):
                skipped['INVALID_SETTLEMENT'] += 1
                continue
            source = '+'.join(sorted(forecast.get('netEstimates', {}))) or 'FALLBACK'
            evidence.append({**forecast, 'day': day, 'code': row['code'], 'reportId': row['reportId'],
                             'source': source, 'verified': bool(row.get('actionCoverageAt')),
                             'observedAt': stamp, 'actualUp': bool(up)})
    recent = sorted({r['day'] for r in evidence})[-5:]
    return {'version': model.VERSION, 'origin': 'RESEARCH_REPLAY' if replay else 'FORWARD',
            'through': through.isoformat(), 'skipped': dict(skipped), 'overall': summarize(evidence),
            'recent': summarize([r for r in evidence if r['day'] in recent]),
            'verified': summarize([r for r in evidence if r['verified']]),
            'bySource': {source: summarize([r for r in evidence if r['source'] == source])
                         for source in sorted({r['source'] for r in evidence})},
            'evidence': evidence}
