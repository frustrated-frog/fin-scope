"""Replay archived opening probabilities and matched ranks across a change in data coverage.

For each disjoint list use --series WARMUP DEVELOPMENT BEFORE REFRESHED [LATER ...].
BEFORE and REFRESHED cover the same dates. Only REFRESHED enters rolling training.
Use --database for a read-only one-price check, then --evidence REPORT to reproduce it offline.
"""
import argparse
from contextlib import closing, nullcontext
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from finscope_market_data.overnight import opening_ceiling, opening_shape, opening_update
from finscope_market_data.overnight import opening_transfer, opening_transfer_metrics
from finscope_market_data.overnight.return_distribution import digest


def evaluate(series, *, db=None, evidence=None):
    if evidence is not None and (db is not None or evidence.get('version') != opening_transfer.VERSION
                                 or len(evidence['groups']) != len(series)):
        raise ValueError('Expected a matching archived evaluation')
    groups = []
    for i, paths in enumerate(series):
        if len(paths) < 4:
            raise ValueError('Each series requires warmup, development, earlier and refreshed archives')
        archives = [json.loads(path.read_text()) for path in paths]
        sources = [{'name': path.name, 'id': digest(data)} for path, data in zip(paths, archives)]
        marks = None
        if evidence is not None:
            group = evidence['groups'][i]
            if group['inputs'] != sources or group['priceId'] != digest(group['prices']):
                raise ValueError('Changed archive or price evidence')
            marks = group['prices']
        result = opening_transfer.replay(*archives, db=db, marks=marks)
        groups.append({**result, 'inputs': sources, 'priceId': digest(result['prices'])})
    return {'version': opening_transfer.VERSION, 'origin': 'FIXED_LIST_REPLAY', 'eligible': False,
            'corporateActionScreened': False, 'securityNamesScreened': False,
            'onePriceChecked': db is not None or bool(evidence and evidence['onePriceChecked']),
            'blendVersion': opening_update.BLEND_VERSION, 'ceilingVersion': opening_ceiling.VERSION,
            'shapeVersion': opening_shape.VERSION, 'groups': groups,
            'periods': opening_transfer_metrics.summarize(groups)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--series', action='append', nargs='+', required=True, type=Path)
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--database', type=Path)
    source.add_argument('--evidence', type=Path)
    parser.add_argument('--output', type=Path, default=Path('data/overnight-opening-transfer'))
    args = parser.parse_args()
    evidence = json.loads(args.evidence.read_text()) if args.evidence else None
    connection = sqlite3.connect(args.database.resolve().as_uri() + '?mode=ro') if args.database else None
    with closing(connection) if connection else nullcontext() as db:
        if db is not None:
            db.execute('BEGIN')
        report = evaluate(args.series, db=db, evidence=evidence)
    args.output.mkdir(parents=True, exist_ok=True)
    path = args.output / datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%d-%H%M%S-%f.json')
    with path.open('x') as file:
        json.dump(report, file, allow_nan=False)
    print(path)
    for period in report['periods']:
        print(period['first'], period['last'], period['forecasts'], 'forecasts')
        for target in ('move', 'priceMove'):
            result = period[target]
            if result['samples']:
                print(target, result['samples'], 'samples', result['bounded']['correct'], 'correct',
                      result['boundedVs']['blend']['gain'], 'vs blend', result['allUp'], 'actual rises')


if __name__ == '__main__':
    main()
