"""Read-only replay; each run has a separate evidence file outside version control."""
import argparse
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from finscope_market_data.overnight.v2_evaluation import evaluate


def run(database, output):
    now = datetime.now(ZoneInfo('Asia/Shanghai')).replace(tzinfo=None)
    with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('BEGIN')
        report = evaluate(db, now, replay=True)
    output.mkdir(parents=True, exist_ok=True)
    key = now.strftime('%Y%m%d-%H%M%S-%f')
    path = output / f'{key}.json'
    with path.open('x') as file:
        json.dump(report, file, allow_nan=False, ensure_ascii=False)
    temporary = output / f'{key}.tmp'
    temporary.write_text(json.dumps(report['summary'], allow_nan=False))
    temporary.replace(output / 'summary.json')
    print(path)
    print(json.dumps(report['summary'], allow_nan=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, default=Path('data/overnight-research.db'))
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    run(args.database, args.output or args.database.parent / 'overnight-v2')
