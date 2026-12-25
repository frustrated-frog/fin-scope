"""Replay first-bar gap and flat-risk signals on a fixed list, without original tail forecasts.

Only for historical diagnostics. Raw prices are not screened for corporate actions.
Read one stock code per line, keep the original list fixed and never publish a live model.
"""
import argparse
from collections import defaultdict, deque
from contextlib import closing
from datetime import date, datetime, timedelta
from itertools import chain
import json
from math import tanh
from pathlib import Path
import sqlite3
from statistics import fmean
from zoneinfo import ZoneInfo

from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight import opening_archive, opening_direction, opening_flat, opening_gap, opening_update
from finscope_market_data.overnight.tail_selection import MIN_PEERS


def sessions(first, last):
    cursor = last + timedelta(days=1)
    result = []
    while True:
        cursor = previous_session(cursor)
        if not cursor or cursor < first:
            break
        result.append(str(cursor))
    return result[::-1]


def score(days):
    groups = [[r for r in d['rows'] if r['move'] is not None] for d in days]
    groups = [group for group in groups if group]
    if not groups:
        return {'samples': 0, 'days': 0}
    rows = list(chain.from_iterable(groups))

    def hits(group, field):
        return sum((r[field] > .5) == (r['move'] > 0) for r in group)

    previous = [hits(group, 'gap') for group in groups]
    current = [hits(group, 'flat') for group in groups]
    matched = [opening_flat.same_count_correct((r['code'], r['gap'], r['flat'], r['move'] > 0)
                                                for r in group) for group in groups]

    def without_best(control):
        gains = [a - b for a, b in zip(current, control)]
        return sum(gains) - max(gains) if len(gains) > 1 else None

    removed = [r for r in rows if r['flat'] <= .5 < r['gap']]
    up = sum(r['move'] > 0 for r in rows)
    return {'samples': len(rows), 'days': len(groups), 'allUp': up, 'allNonUp': len(rows) - up,
            'gapCorrect': sum(previous), 'flatCorrect': sum(current), 'sameCountCorrect': sum(matched),
            'withoutBestVsGap': without_best(previous), 'withoutBestVsSameCount': without_best(matched),
            'blockedFalseAlarms': sum(r['move'] <= 0 for r in removed), 'lostHits': sum(r['move'] > 0 for r in removed),
            'dailyBrier': {key: fmean(fmean((r[key] - (r['move'] > 0)) ** 2 for r in group) for group in groups)
                           for key in ('gap', 'flat')}}


def forecast(db, day, bars, history):
    sample = list(chain.from_iterable(history))
    model = opening_direction.fit(sample, day)
    if not model:
        return None
    flat = opening_flat.fit(sample, model['trainingId'])
    gap = opening_gap.freeze(db, day, bars, model['trainingId'])
    rows = []
    for code, bar in bars.items():
        logit = opening_direction.opening_score(model, bar) + opening_gap.adjustment(gap, code, bar)
        prior = .5 + .5 * tanh(logit / 2)
        rows.append({'code': code, 'bar': bar.model_dump(mode='json'), 'gap': prior,
                     'flat': opening_flat.predict(flat, bar, prior)})
    return {'day': day, 'model': model, 'flat': flat, 'gap': gap, 'rows': rows}


def evaluate(db, codes, first, last, *, warmup_only=False):
    if first > last or len(codes) < MIN_PEERS or len(set(codes)) != len(codes):
        raise ValueError('Invalid date range or fixed universe')
    start = str(first) if warmup_only else opening_update.history_start(str(first))
    end = str(last + timedelta(days=1))
    panel = defaultdict(lambda: defaultdict(dict))
    for code in sorted(codes):
        for day, stamp, bar in opening_update.bars(db, code, start, end):
            panel[day][code][stamp] = bar
    history = deque(maxlen=opening_update.CALIBRATION_DAYS)
    results, skipped = [], []
    missing_open, missing_exit, unscored = 0, 0, 0
    for day in sessions(date.fromisoformat(start), last):
        bars = panel.get(day, {})
        quotes = {c: s[opening_update.START] for c, s in bars.items() if opening_update.START in s}
        result = None
        if day >= str(first) and quotes:
            if warmup_only:
                # Keep the initial sessions even before a gap-control model can be fitted.
                result = {'day': day, 'rows': [{'code': c, 'bar': bar.model_dump(mode='json')}
                                               for c, bar in quotes.items()]}
            else:
                result = forecast(db, day, quotes, history)
        # Only now may today's target enter the score and the next day's training window.
        outcomes, batch = {}, []
        for code, stamps in bars.items():
            opening, exit_bar = stamps.get(opening_update.START), stamps.get(opening_update.TARGET)
            if opening and exit_bar:
                move = exit_bar.close / opening.close - 1
                outcomes[code] = move
                batch.append((day, code, opening_update.features(opening), move))
        if day >= str(first):
            missing_open += len(codes) - len(quotes)
            missing_exit += len(quotes) - len(outcomes)
            if result:
                for row in result['rows']:
                    row['move'] = outcomes.get(row['code'])
                results.append(result)
            else:
                skipped.append({'day': day, 'reason': 'NO_OPENING' if not quotes else 'NO_MODEL'})
                unscored += len(outcomes)
        if not warmup_only and len(batch) >= MIN_PEERS:
            history.append(batch)
    if warmup_only:
        counts = [sum(row['move'] is not None for row in w['rows']) for w in results]
        return {'origin': opening_archive.WARMUP, 'version': opening_update.VERSION, 'eligible': False,
                'corporateActionScreened': False, 'codes': sorted(codes), 'first': str(first), 'last': str(last),
                'skipped': skipped, 'windows': results, 'missingOpening': missing_open, 'missingExit': missing_exit,
                'summary': {'trainingDays': sum(n >= MIN_PEERS for n in counts),
                            'trainingSamples': sum(n for n in counts if n >= MIN_PEERS)}}
    months = sorted({d['day'][:7] for d in results})
    return {'origin': 'FIRST_BAR_GAP_CONTROL', 'version': opening_flat.VERSION, 'eligible': False,
            'corporateActionScreened': False, 'codes': sorted(codes), 'first': str(first), 'last': str(last),
            'skipped': skipped, 'summary': score(results),
            'missingOpening': missing_open, 'missingExit': missing_exit, 'noModel': unscored,
            'months': {m: score([d for d in results if d['day'][:7] == m]) for m in months}, 'windows': results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, default=Path('data/overnight-research.db'))
    parser.add_argument('--codes', type=Path, required=True)
    parser.add_argument('--first', type=date.fromisoformat, required=True)
    parser.add_argument('--last', type=date.fromisoformat, required=True)
    parser.add_argument('--warmup-only', action='store_true',
                        help='Export training observations without forecasts for the first archive of a replay')
    parser.add_argument('--output', type=Path, default=Path('data/overnight-opening-stability'))
    args = parser.parse_args()
    codes = [s.strip() for s in args.codes.read_text().splitlines() if s.strip()]
    now = datetime.now(ZoneInfo('Asia/Shanghai'))
    if args.last >= now.date():
        parser.error('Choose completed historical sessions only')
    with closing(sqlite3.connect(args.database.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('BEGIN')
        report = evaluate(db, codes, args.first, args.last, warmup_only=args.warmup_only)
    args.output.mkdir(parents=True, exist_ok=True)
    path = args.output / (now.strftime('%Y%m%d-%H%M%S-%f') + '.json')
    with path.open('x') as file:
        json.dump(report, file, ensure_ascii=False, allow_nan=False)
    print(path)
    print(report['summary'])


if __name__ == '__main__':
    main()
