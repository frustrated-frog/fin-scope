"""Replay archived opening probabilities and matched ranks across a change in data coverage.

For each disjoint list use --series WARMUP DEVELOPMENT BEFORE REFRESHED [LATER ...].
BEFORE and REFRESHED cover the same dates. Only REFRESHED enters rolling training.
Use --no-before and omit BEFORE for panels without a coverage comparison.
Use --database for a read-only one-price check, then --evidence REPORT to reproduce it offline.
"""
import argparse
from contextlib import closing, nullcontext
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from finscope_market_data.overnight import opening_ceiling, opening_resolution, opening_shape, opening_update
from finscope_market_data.overnight import opening_transfer, opening_transfer_metrics
from finscope_market_data.overnight.return_distribution import digest


def evaluate(series, *, db=None, evidence=None, resolution=False, no_before=False):
    if evidence is not None and (db is not None or evidence.get('version') != opening_transfer.VERSION
                                 or bool(evidence.get('noBefore')) != no_before
                                 or len(evidence['groups']) != len(series)):
        raise ValueError('Expected a matching archived evaluation')
    groups = []
    for i, paths in enumerate(series):
        if len(paths) < (3 if no_before else 4):
            raise ValueError('Missing warmup, development or evaluation archive')
        archives = [json.loads(path.read_text()) for path in paths]
        sources = [{'name': path.name, 'id': digest(data)} for path, data in zip(paths, archives)]
        marks = None
        if evidence is not None:
            group = evidence['groups'][i]
            if group['inputs'] != sources or group['priceId'] != digest(group['prices']):
                raise ValueError('Changed archive or price evidence')
            marks = group['prices']
        if no_before:
            archives.insert(2, None)
        result = opening_transfer.replay(*archives, db=db, marks=marks, resolution=resolution)
        groups.append({**result, 'inputs': sources, 'priceId': digest(result['prices'])})
    periods = opening_transfer_metrics.summarize(groups)
    return {'version': opening_transfer.VERSION, 'origin': 'FIXED_LIST_REPLAY', 'eligible': False,
            'corporateActionScreened': False, 'securityNamesScreened': False,
            'onePriceChecked': db is not None or bool(evidence and evidence['onePriceChecked']),
            **({'resolutionVersion': opening_resolution.VERSION,
                'combined': opening_transfer_metrics.combined(groups)} if resolution else {}),
            **({'noBefore': True} if no_before else {}),
            'blendVersion': opening_update.BLEND_VERSION, 'ceilingVersion': opening_ceiling.VERSION,
            'shapeVersion': opening_shape.VERSION, 'groups': groups,
            'periods': periods}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--series', action='append', nargs='+', required=True, type=Path)
    parser.add_argument('--no-before', action='store_true', help='Omit the earlier coverage archive')
    parser.add_argument('--resolution', action='store_true', help='Include the shadow price-grid and shape probability')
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
        report = evaluate(args.series, db=db, evidence=evidence, resolution=args.resolution, no_before=args.no_before)
    args.output.mkdir(parents=True, exist_ok=True)
    path = args.output / datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%d-%H%M%S-%f.json')
    with path.open('x') as file:
        json.dump(report, file, allow_nan=False)
    print(path)
    if args.resolution:
        full = report['combined']['move']
        if full['samples']:
            print('All periods', full['days'], 'days', full['samples'], 'samples',
                  full['probability']['correct'], 'base', full['resolution']['correct'], 'resolution')
    for period in report['periods']:
        print(period['first'], period['last'], period['forecasts'], 'forecasts')
        for target in ('move', 'priceMove'):
            result = period[target]
            if result['samples']:
                print(target, result['samples'], 'samples', result['bounded']['correct'], 'correct',
                      result['boundedVs']['blend']['gain'], 'vs blend', result['allUp'], 'actual rises')
                if args.resolution:
                    print('resolution', result['resolution']['correct'], 'correct',
                          result['resolutionVs']['probability']['gain'], 'vs base')


if __name__ == '__main__':
    main()
