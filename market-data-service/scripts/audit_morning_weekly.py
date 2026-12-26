"""Check weekly re-fits against a morning-scan.json[.gz] generated with --all-offsets."""
import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path

from finscope_market_data.overnight import morning_weekly_review


def evaluate(path):
    opener = gzip.open if path.suffix == '.gz' else open
    with opener(path, 'rb') as source:
        raw = source.read()
    reference = sha256(raw).hexdigest()
    report = json.loads(raw)
    del raw
    result = morning_weekly_review.audit(report)
    result['replayId'] = reference
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--replay', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    result = evaluate(args.replay)
    data = json.dumps(result, ensure_ascii=False, allow_nan=False)
    with args.output.open('x', encoding='utf-8') as handle:
        handle.write(data)
    print(json.dumps({name: row['gain'] if row else None
                      for name, row in result['modes']['price']['summary']['price'].items()}))


if __name__ == '__main__':
    main()
