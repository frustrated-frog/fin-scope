"""Prepare a research-only local release before next week. No provider or service database writes."""
import argparse
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from finscope_market_data.overnight import morning_rank_model as release, morning_rank_training


def now():
    return datetime.now(ZoneInfo('Asia/Shanghai')).replace(tzinfo=None)


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as folder:
        stage = Path(folder) / path.name
        stage.write_text(json.dumps(value, allow_nan=False, indent=2), encoding='utf-8')
        os.link(stage, path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, required=True)
    parser.add_argument('--codes', type=Path, required=True)
    parser.add_argument('--first', type=date.fromisoformat, required=True)
    args = parser.parse_args()
    week = release.monday(now().date()) + timedelta(days=7)
    path = release.location(args.database, week)
    if path.exists():
        parser.error(f'已存在该周的冻结模型，保留 {path}')
    codes = [s.strip() for s in args.codes.read_text(encoding='utf-8').splitlines() if s.strip()]
    value = morning_rank_training.prepare(args.database, codes, args.first, now)
    if not release.valid(value, week) or now().date() >= week:
        parser.error('模型未在本周完成')
    save(path, value)
    fit = value['model']
    print(f"已预存 {week} 当周研究模型，{fit['days']} 个训练日，{fit['pairs']} 对，"
          f"标签最晚至 {fit['through']}。仅供前向核验。")
    print(path, value['fingerprint'])


if __name__ == '__main__':
    main()
