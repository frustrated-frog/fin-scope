"""Read-only paired audit of automatic holding forecasts, with research replay kept separate."""
import argparse
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from finscope_market_data.overnight import holding_review


def run(database, output):
    now = datetime.now(ZoneInfo('Asia/Shanghai')).replace(tzinfo=None)
    with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        results = [holding_review.evaluate(db, now, replay=replay) for replay in (False, True)]
    output.mkdir(parents=True, exist_ok=True)
    path = output / (now.strftime('%Y%m%d-%H%M%S-%f') + '.json')
    with path.open('x') as handle:
        json.dump({r['origin']: r for r in results}, handle, ensure_ascii=False, allow_nan=False)
    print(path)
    for result in results:
        print(result['origin'], result['skipped'])
        for group in ('overall', 'recent', 'verified'):
            print(group, result[group])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, default=Path('data/overnight-research.db'))
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    run(args.database, args.output or args.database.parent / 'overnight-holding-direction')
