"""Read-only chronological replay of the residual morning forecast on archived raw bars."""
import argparse
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from finscope_market_data.overnight.opening_review import report


def run(database, output):
    now = datetime.now(ZoneInfo('Asia/Shanghai')).replace(tzinfo=None)
    evidence = []
    with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('BEGIN')
        summary = report(db, now, replay=True, archive=evidence)
    output.mkdir(parents=True, exist_ok=True)
    key = now.strftime('%Y%m%d-%H%M%S-%f')
    path = output / f'{key}.json'
    with path.open('x') as file:
        json.dump({'summary': summary, 'evidence': evidence}, file, ensure_ascii=False, allow_nan=False)
    temporary = output / f'{key}.tmp'
    temporary.write_text(json.dumps(summary, ensure_ascii=False, allow_nan=False))
    temporary.replace(output / 'summary.json')
    print(path)
    for group in summary['groups']:
        print({k: v for k, v in group.items() if k != 'windows'})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, default=Path('data/overnight-research.db'))
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    run(args.database, args.output or args.database.parent / 'overnight-opening')
