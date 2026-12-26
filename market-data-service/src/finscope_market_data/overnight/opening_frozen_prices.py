"""Audit sealed 10:00 prices separately from the original list's trading outcomes."""
from collections import defaultdict

from finscope_market_data.overnight import opening_liquidity, opening_marks, opening_quota


def _price(row, quote, mark, through):
    day, code, status = row['day'], row['code'], row['status']
    result = {'day': day, 'code': code, 'status': status}
    if status in ('NO_MARK', 'INVALID_MARK') and mark is None:
        return result
    if status not in ('EX_DATE', 'PRICED') or not opening_marks.verified(mark, quote, day, through):
        raise ValueError('Invalid frozen price mark')
    if status == 'EX_DATE':
        return result
    bar, start = mark['bar'], quote['bar']['close']
    checked = {'start': start, 'end': bar['close'], 'up': bar['close'] > start, 'onePrice': bar['high'] == bar['low'],
               'source': mark['source'], 'frozenAt': mark['frozenAt']}
    if type(row.get('verified')) is not bool or any(row.get(k) != v for k, v in checked.items()):
        raise ValueError('Price direction does not match the frozen bars')
    return {**result, **checked, 'verified': row['verified'], 'priceMove': bar['close'] / start - 1}


def index(inputs, through):
    """Use only sessions with the price protocol. Keep even missing marks for the quota."""
    if 'priceComparisonVersion' not in inputs:
        return {}
    report = inputs['report'].get('priceDirection') or {}
    if ('flatHistoryVersion' not in inputs or inputs['priceComparisonVersion'] != opening_marks.VERSION
            or report.get('version') != opening_marks.VERSION):
        raise ValueError('Unknown frozen price comparison version')
    rows = report['rows']
    pending = {(r['day'], r['code']): r for r in rows}
    if len(pending) != len(rows):
        raise ValueError('Duplicate frozen price record')
    result = {}
    for item in inputs['evidence']:
        day = item['plan']['day']
        marks = item.get('priceMarks', {})
        enabled = item['plan'].get('priceMarkVersion') and through > opening_marks.bounds(day)[0]
        quotes = item['quotes'] if enabled else {}
        if not marks.keys() <= quotes.keys():
            raise ValueError('Unlisted frozen price mark')
        for code, quote in quotes.items():
            key = day, code
            if key not in pending:
                raise ValueError('Missing frozen price record')
            result[key] = _price(pending.pop(key), quote, marks.get(code), through)
    if pending:
        raise ValueError('Unlisted frozen price record')
    return result


def compare(rows, prices, fields, *, quota):
    """Rebuild the same-stock comparison for this fee and forecast origin only."""
    records, daily = [], defaultdict(list)
    for row in rows:
        price = prices.get((row['day'], row['code']))
        if price is None:
            continue
        record = {**price, 'tradeLabel': 'up' in row}
        if 'up' in row and 'up' in price:
            record['directionChanged'] = row['up'] != price['up']
        if all(row[k] is not None for k in fields):
            record.update({k: row[k] for k in fields})
        if opening_liquidity.ROTATED in row:
            record.update({k: row[k] for k in opening_liquidity.DECISIONS})
        records.append(record)
        daily[row['day']].append(record)
    if not records:
        return None
    result = opening_marks.summarize(records, fields)
    result['directionChanges'] = sum(r.get('directionChanged', False) for r in records)
    if quota:
        result['flatHistoryQuota'] = opening_quota.compare(
            daily.items(), base='trial', trial='flatHistory', target='priceMove')
        if 'activityShift' in fields:
            result['activityShiftQuota'] = opening_quota.compare(
                daily.items(), base='flatHistory', trial='activityShift', target='priceMove')
            if comparison := opening_liquidity.compare_frozen(daily.items(), target='priceMove'):
                result['activityQuota'] = comparison
    return result
