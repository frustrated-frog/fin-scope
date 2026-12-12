"""Audit original scans and daily close outcomes without altering archived predictions."""
import argparse
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from finscope_market_data.overnight.pool_audit import evaluate


def run(database, output):
    now = datetime.now(ZoneInfo('Asia/Shanghai')).replace(tzinfo=None)
    packages = [database.parent / name for name in ('tdx-daily-packages', 'paper-cross-daily-packages')]
    with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        report = evaluate(db, packages, now)
    output.mkdir(parents=True, exist_ok=True)
    path = output / (now.strftime('%Y%m%d-%H%M%S-%f') + '.json')
    with path.open('x', encoding='utf-8') as file:
        json.dump(report, file, ensure_ascii=False, allow_nan=False)
    print(path)
    for group in report['summary']['groups']:
        metrics = {k: v for k, v in group.items() if k not in ('days', 'reasons', 'risk')}
        metrics['risk'] = {k: v for k, v in group['risk'].items() if k != 'days'}
        print(json.dumps(metrics, allow_nan=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, default=Path('data/overnight-research.db'))
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    run(args.database, args.output or args.database.parent / 'overnight-pool')
