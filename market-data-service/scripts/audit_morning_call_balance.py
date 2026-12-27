"""Compare merged tail direction scores in an existing morning-scan.json[.gz] with --all-offsets."""
import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path

from finscope_market_data.overnight import morning_call_balance_replay


def evaluate(path):
    opener = gzip.open if path.suffix == '.gz' else open
    with opener(path, 'rb') as stream:
        data = stream.read()
    reference = sha256(data).hexdigest()
    report = json.loads(data)
    del data
    result = morning_call_balance_replay.audit(report)
    return {**result, 'replayId': reference}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--replay', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    try:
        result = evaluate(args.replay)
        data = json.dumps(result, ensure_ascii=False, allow_nan=False)
        with args.output.open('x', encoding='utf-8') as stream:
            stream.write(data)
    except (OSError, EOFError, ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError) as error:
        parser.error(f'Cannot audit morning call balance. {error}')
    weekly = result['modes']['price']['summary']['price']['weekly']
    print(json.dumps(weekly['primary'] if weekly else None))


if __name__ == '__main__':
    main()
