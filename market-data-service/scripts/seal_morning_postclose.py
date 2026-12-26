"""收盘后登记最近一次尾盘原预测的独立对照。次一交易日 09:15 起拒绝补发。"""
import argparse
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from finscope_market_data.forecast import calendar_update
from finscope_market_data.overnight import morning_postclose as postclose


def now():
    return datetime.now(ZoneInfo('Asia/Shanghai')).replace(tzinfo=None)


def _inputs_only(action, table, column, database, source):
    if action == sqlite3.SQLITE_READ and table not in ('overnight_automation_job', 'overnight_prediction'):
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def seal(database, signal):
    calendar_update.restore(database.parent)
    with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        db.set_authorizer(_inputs_only)
        value = postclose.prepare(db, signal, now)
    path = postclose.save(database, value, now)
    return path, value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, required=True)
    parser.add_argument('--signal', type=date.fromisoformat, required=True)
    args = parser.parse_args()
    try:
        path, value = seal(args.database, args.signal)
    except FileExistsError:
        parser.error(f'已登记，保留原文件 {postclose.location(args.database, args.signal)}')
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, sqlite3.Error) as error:
        parser.error(f'无法核验原预测或登记时间，未生成对照。{error}')
    print(f"{value['signalDate']} 盘后登记 {len(value['rows'])} 只，"
          f"核验 {value['targetDate']} 开盘至十点。仅供研究，不更改主榜。")
    print(path, value['fingerprint'])


if __name__ == '__main__':
    main()
