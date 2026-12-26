"""Audit an existing morning-scan.json using the exact minute source and local TDX packages."""
import argparse
from contextlib import closing
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from finscope_market_data.overnight import morning_anchor_audit, opening_scan_archive
from finscope_market_data.providers.tdx_package import TdxDailyPackageService


def quotes(directory, day, universe):
    path = directory / (day.replace('-', '') + '.zip')
    if not path.is_file():
        return {}, None
    raw, session = path.read_bytes(), date.fromisoformat(day)
    result, seen = {}, set()
    for row in TdxDailyPackageService.parse_research_session(raw, session):
        code = f'{row.symbol.code}.{row.symbol.market.value}'
        if not row.is_a_share or code not in universe:
            continue
        if code in seen or row.business_date != session:
            raise ValueError('Duplicate or misdated daily anchor')
        seen.add(code)
        if min(row.volume, row.amount, row.open, row.close, row.low) > 0 and row.high >= row.low:
            result[code] = row
    return result, sha256(raw).hexdigest()


def evaluate(database, replay, directory):
    if not directory.is_dir():
        raise ValueError('Missing daily package directory')
    raw = replay.read_bytes()
    report = json.loads(raw)
    reference = sha256(raw).hexdigest()
    del raw
    source = report['source']
    counts = dict.fromkeys(sorted(source['counts']), 0)
    signature = sha256()
    with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        tape = opening_scan_archive.sessions(db, source['sessions'], counts, signature)
        result = morning_anchor_audit.audit(report, tape, lambda day: quotes(directory, day, counts))
    if counts != source['counts'] or signature.hexdigest() != source['inputId']:
        raise ValueError('Minute source differs from archived morning input')
    result['replayId'] = reference
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', required=True, type=Path)
    parser.add_argument('--replay', required=True, type=Path)
    parser.add_argument('--market-packages', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    result = evaluate(args.database, args.replay, args.market_packages)
    with args.output.open('x', encoding='utf-8') as handle:
        json.dump(result, handle, ensure_ascii=False, allow_nan=False)
    print(json.dumps({m: row['total'] for m, row in result['modes'].items()}))


if __name__ == '__main__':
    main()
