"""Independent first-observed 10:00 prices for frozen opening quotes, never proxy fills."""
from datetime import datetime
from statistics import fmean

from finscope_market_data.overnight.models import MinuteBar
from finscope_market_data.overnight.return_distribution import digest
from finscope_market_data.overnight.tail_selection import TARGET

VERSION = 'opening-price-mark-v1'
SOURCES = ('EASTMONEY_5M_RAW', 'SINA_5M_RAW')


def key(day, code):
    return f'opening-price|{day}|{code}'


def bounds(day):
    return datetime.fromisoformat(f'{day}T{TARGET}:20'), datetime.fromisoformat(f'{day}T11:30')


def target(batch, day):
    if getattr(batch, 'source', None) not in SOURCES:
        return None
    stamp = datetime.fromisoformat(f'{day}T{TARGET}')
    bars = [bar for bar in batch if bar.ended_at == stamp]
    if len(bars) != 1 or bars[0].amount <= 0:
        return None
    return bars[0]


def snapshot(quote, bar, source, requested, frozen):
    value = {'version': VERSION, 'code': quote['code'], 'quoteId': quote['fingerprint'],
             'source': source, 'requestedAt': requested.isoformat(), 'frozenAt': frozen.isoformat(),
             'bar': bar.model_dump(mode='json')}
    return {**value, 'fingerprint': digest(value)}


def verified(mark, quote, day, through):
    """The caller verifies the plan and opening quote. A later revision cannot replace this mark."""
    if not isinstance(mark, dict):
        return False
    try:
        bar = MinuteBar.model_validate(mark['bar'])
        requested = datetime.fromisoformat(mark['requestedAt'])
        frozen = datetime.fromisoformat(mark['frozenAt'])
        start, end = bounds(day)
        return (start <= requested <= frozen < min(through, end)
                and mark['source'] in SOURCES and bar.amount > 0
                and bar.ended_at == datetime.fromisoformat(f'{day}T{TARGET}')
                and mark == snapshot(quote, bar, mark['source'], requested, frozen))
    except (KeyError, TypeError, ValueError):
        return False


def direction_scores(sample, fields):
    result = {}
    for field in fields:
        paired = [r for r in sample if field in r]
        if not paired:
            continue
        result[field] = {
            'samples': len(paired), 'up': sum(r['up'] for r in paired),
            'correct': sum((r[field] > .5) == r['up'] for r in paired),
            'hits': sum(r[field] > .5 and r['up'] for r in paired),
            'falseAlarms': sum(r[field] > .5 and not r['up'] for r in paired),
            'brier': fmean((r[field] - r['up']) ** 2 for r in paired)}
    return result


def summarize(rows, fields):
    """One record per day and stock. Keep the price denominator independent of trade eligibility."""
    priced = [r for r in rows if 'up' in r]

    checked = [r for r in priced if r['verified']]
    return {'version': VERSION, 'days': len({r['day'] for r in rows}),
            'quotes': len(rows), 'samples': len(priced), 'verified': len(checked),
            'missing': sum(r['status'] == 'NO_MARK' for r in rows),
            'invalid': sum(r['status'] == 'INVALID_MARK' for r in rows),
            'exDates': sum(r['status'] == 'EX_DATE' for r in rows),
            'onePrice': sum(r['onePrice'] for r in priced),
            'withoutTradeLabel': sum(not r['tradeLabel'] for r in priced),
            'scores': direction_scores(priced, fields), 'verifiedScores': direction_scores(checked, fields),
            'rows': rows}


def list_check(rows, records, fields):
    """Share each price across lists, but only count trade labels from this exact list."""
    paired = []
    for row in rows:
        mark = records.get(row['code'])
        if mark is None or 'probability' not in row:
            continue
        settled = row['status'] == 'SETTLED'
        check = {**mark, 'tradeLabel': settled}
        if settled and mark['status'] == 'PRICED':
            check['directionChanged'] = (row['actualMove'] > 0) != mark['up']
        paired.append(check)
    if not paired:
        return None
    result = summarize(paired, fields)
    result['directionChanges'] = sum(r.get('directionChanged', False) for r in paired)
    # Stock names and model probabilities already travel with the original list.
    keys = ('code', 'status', 'verified', 'end', 'up', 'onePrice', 'source', 'frozenAt', 'directionChanged')
    result['rows'] = [{k: r[k] for k in keys if k in r} for r in paired]
    return result
