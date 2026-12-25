"""Check the direction/return blend on consecutive frozen fixed-list replay archives."""
import argparse
from collections import deque
from datetime import datetime
import json
from pathlib import Path
from statistics import fmean
from zoneinfo import ZoneInfo

from finscope_market_data.overnight import opening_archive, opening_flat, opening_update as model
from finscope_market_data.overnight.tail_selection import MIN_PEERS


def score(pairs):
    if not pairs:
        return {'samples': 0}

    def counts(index):
        return {'correct': sum((p[index] > .5) == p[3] for p in pairs),
                'hits': sum(p[index] > .5 and p[3] for p in pairs),
                'falseAlarms': sum(p[index] > .5 and not p[3] for p in pairs),
                'brier': fmean((p[index] - p[3]) ** 2 for p in pairs)}

    return {'samples': len(pairs), 'up': sum(p[3] for p in pairs), 'base': counts(1), 'blend': counts(2),
            'sameCountCorrect': opening_flat.same_count_correct(pairs)}


def summarize(days):
    paired = [row for row in days if row['samples']]
    summary = {'days': len(paired), 'unscored': len(days) - len(paired),
               'samples': sum(r['samples'] for r in paired)}
    if not paired:
        return summary
    for key in ('base', 'blend'):
        summary[key] = {k: sum(r[key][k] for r in paired) for k in ('correct', 'hits', 'falseAlarms')}
        summary[key]['dailyBrier'] = fmean(r[key]['brier'] for r in paired)
    gains = [r['blend']['correct'] - r['base']['correct'] for r in paired]
    summary.update(up=sum(r['up'] for r in paired), sameCountCorrect=sum(r['sameCountCorrect'] for r in paired),
                   gainWithoutBest=sum(gains) - max(gains) if len(gains) > 1 else None)
    return summary


def evaluate(warmup, periods):
    codes = sorted(warmup['codes'])
    universe = set(codes)
    previous, history, results = None, deque(), []
    for index, data in enumerate([warmup, *periods]):
        previous = opening_archive.check_archive(data, codes, previous, warmup=index == 0)
        days = []
        for window in data['windows']:
            day = window['day']
            bars = opening_archive.quotes(window, universe)
            fitted = opening_archive.fit(history, day) if index else None
            forecasts = {c: model.predict(fitted, bar) for c, bar in bars.items()} if fitted else {}
            # Today's label cannot affect the forecast, including which codes receive one.
            batch = opening_archive.settle(window, bars)
            pairs = [(c, forecasts[c]['probability'], forecasts[c][model.BLEND], y > 0)
                     for _, c, _, y in batch if forecasts]
            if index:
                days.append({'day': day, 'quotes': len(bars), 'missingExit': len(bars) - len(batch),
                             'through': fitted['through'] if fitted else None, **score(pairs)})
            if len(batch) >= MIN_PEERS:
                history.append((day, batch))
        if index:
            results.append({'first': data['first'], 'last': data['last'], 'skipped': data['skipped'],
                            'summary': summarize(days), 'days': days})
    return {'version': model.BLEND_VERSION, 'origin': 'FIXED_LIST_REPLAY', 'eligible': False,
            'corporateActionScreened': False, 'codes': codes, 'periods': results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--warmup', type=Path, required=True)
    parser.add_argument('periods', nargs='+', type=Path)
    parser.add_argument('--output', type=Path, default=Path('data/overnight-opening-blend'))
    args = parser.parse_args()
    archives = [args.warmup, *args.periods]
    report = evaluate(json.loads(args.warmup.read_text()), [json.loads(p.read_text()) for p in args.periods])
    report['inputs'] = [p.name for p in archives]
    args.output.mkdir(parents=True, exist_ok=True)
    path = args.output / datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%d-%H%M%S-%f.json')
    with path.open('x') as file:
        json.dump(report, file, allow_nan=False)
    print(path)
    for period in report['periods']:
        print(period['first'], period['last'], period['summary'])


if __name__ == '__main__':
    main()
