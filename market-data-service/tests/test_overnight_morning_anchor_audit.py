import importlib.util
import json
import sqlite3
from contextlib import closing
from copy import deepcopy
from datetime import date
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

from finscope_market_data.overnight import morning_anchor_audit as audit, morning_scan_replay
from finscope_market_data.overnight import opening_scan
from finscope_market_data.overnight.return_distribution import digest
from test_overnight_morning_scan import CODES, DATES, market


spec = importlib.util.spec_from_file_location(
    'anchor_cli', Path(__file__).parents[1] / 'scripts/audit_morning_anchors.py')
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)


def sample():
    dates = DATES[:10]
    sessions = market(dates)
    lists, groups = {}, {}
    for mode in ('price', 'volume'):
        scanner = opening_scan.HistoricalScan(mode == 'volume')
        lists[mode] = [scanner.scan(d, m) for d, m in sessions[:-1]]
        days = []
        for i in range(6, len(dates) - 1):
            code = lists[mode][i]['14:30'][0]['code']
            issued = [dict(code=code, cutoff=t) for t in audit.CUTOFFS]
            days.append(dict(day=dates[i], targetDay=dates[i + 1], issued=issued,
                             latest=[dict(**issued[-1], price=True)]))
        groups[mode] = dict(days=days)
    source = dict(sessions=dates, counts=dict.fromkeys(CODES, 48 * len(dates)), listsId=digest(lists))
    report = dict(version=morning_scan_replay.VERSION, source=source, warmup=6, origin='REPLAY', lists=lists,
                  schedules=[dict(offset=0, groups=groups)])
    return sessions, report, groups['price']['days'][0]['latest'][0]['code']


def quote(day, code, *, opening=10., close=10., amount=1., high=10.5):
    symbol = SimpleNamespace(code=code[:6], market=SimpleNamespace(value=code[-2:]))
    return SimpleNamespace(symbol=symbol, is_a_share=True, business_date=date.fromisoformat(day),
                           open=opening, close=close, volume=1, low=8.9, high=high, amount=amount)


def test_change_only_affects_the_next_scan_but_six_days_of_features():
    sessions, report, code = sample()
    original = deepcopy(report)

    def daily(day):
        return {code: quote(day, code, close=9. if day == DATES[6] else 10.)}, day

    result = audit.audit(report, sessions, daily)
    assert result['summary']['closeDifferences'] == 1
    assert result['eligible'] is result['prospective'] is False
    days = result['modes']['price']['days']
    assert not days[0]['slots'] and not days[2]['slots']
    for cut in audit.CUTOFFS:
        assert days[1]['slots'][cut]['removed'] == [code]
    total = result['modes']['price']['total']
    assert (total['forecasts'], total['prior'], total['pastSix']) == (3, 1, 2)
    assert (total['removed'], total['added'], total['labelChanges']) == (2, 2, 0)
    assert total['uniqueRemoved'] == total['uniqueAdded'] == 1
    assert report == original


def test_membership_distinguishes_reordering_moving_between_slots_and_leaving_the_pool():
    def selected(first, second):
        return {'14:30': [dict(code=c) for c in first], '14:45': [dict(code=c) for c in second]}

    slots, stats = audit._membership(selected('ABC', 'ACD'), selected('BAC', 'BCE'))
    assert slots == {'14:45': dict(removed=['A', 'D'], added=['B', 'E'])}
    assert stats == dict(removed=2, added=2, orderOnly=1, changedScans=1,
                         uniqueRemoved=1, uniqueAdded=1, changedSlot=2)


def test_unavailable_marks_do_not_create_new_prices_or_candidate_replacements():
    sessions, report, code = sample()
    for day, stamp in ((5, '15:00'), (7, '10:00')):
        bars = dict(sessions[day][1][code])
        bars[stamp] = bars[stamp].model_copy(update={'amount': 0.})
        sessions[day][1][code] = bars
    for group in report['schedules'][0]['groups'].values():
        group['days'][0]['latest'][0]['price'] = None

    def daily(day):
        if day == DATES[9]:
            return {}, None
        return {code: quote(day, code, close=9. if day == DATES[5] else 10.005)}, day

    result = audit.audit(report, sessions, daily)
    counts = result['modes']['price']['total']
    assert result['summary']['closeDifferences'] == counts['changedScans'] == 0
    assert counts['unknownPrior'] == 1 and counts['unknownSix'] == 3
    assert counts['observed'] == 2 and counts['matched'] == 1


def test_cross_check_counts_alternative_open_and_out_of_range_ten_without_relabelling():
    sessions, report, code = sample()

    def daily(day):
        return {code: quote(day, code, opening=10.3 if day == DATES[7] else 10.,
                            high=10.1 if day == DATES[8] else 10.5)}, day

    total = audit.audit(report, sessions, daily)['modes']['price']['total']
    assert total['matched'] == 3 and total['openDifferences'] == total['labelChanges'] == total['tenOutside'] == 1
    report['schedules'][0]['groups']['price']['days'][0]['latest'][0]['price'] = False
    with pytest.raises(ValueError, match='direction'):
        audit.audit(report, sessions, daily)


def test_rejects_mismatched_slots_lists_and_market_fingerprints():
    sessions, report, _ = sample()

    def daily(day):
        return {}, None

    report['marketShift'] = dict(contexts={DATES[i]: dict(previous=DATES[i - 1], packageId='changed')
                                           for i in range(6, 9)})
    with pytest.raises(ValueError, match='package'):
        audit.audit(report, sessions, daily)
    report.pop('marketShift')
    row = report['schedules'][0]['groups']['volume']['days'][2]['latest'][0]
    row['cutoff'] = '14:30'
    with pytest.raises(ValueError, match='forecast list'):
        audit.audit(report, sessions, daily)
    report['lists']['price'][6]['14:30'].pop()
    with pytest.raises(ValueError, match='fingerprint'):
        audit.audit(report, sessions, daily)
    report['source']['listsId'] = digest(report['lists'])
    with pytest.raises(ValueError, match='Original scan'):
        audit.audit(report, sessions, daily)


def test_daily_packages_require_distinct_stocks_correct_date_and_trades(tmp_path, monkeypatch):
    day, code = DATES[0], CODES[0]
    assert cli.quotes(tmp_path, day, CODES) == ({}, None)
    (tmp_path / (day.replace('-', '') + '.zip')).write_bytes(b'daily')
    rows = [quote(day, code), quote(day, CODES[1], amount=0.)]
    monkeypatch.setattr(cli.TdxDailyPackageService, 'parse_research_session', lambda raw, session: rows)
    assert cli.quotes(tmp_path, day, CODES) == ({code: rows[0]}, sha256(b'daily').hexdigest())
    rows.append(rows[0])
    with pytest.raises(ValueError, match='Duplicate'):
        cli.quotes(tmp_path, day, CODES)
    rows[:] = [quote(DATES[1], code)]
    with pytest.raises(ValueError, match='misdated'):
        cli.quotes(tmp_path, day, CODES)


def test_cli_requires_the_exact_minute_archive_and_never_writes_to_it(tmp_path):
    sessions, report, _ = sample()
    path, replay = tmp_path / 'minutes.db', tmp_path / 'morning-scan.json'
    signature = sha256()
    with closing(sqlite3.connect(path)) as db:
        db.execute('CREATE TABLE overnight_historical_minute(code, ended_at, payload)')
        for _, rows in sessions:
            for code, bars in sorted(rows.items()):
                for _, bar in sorted(bars.items()):
                    stamp, raw = bar.ended_at.isoformat(), bar.model_dump_json()
                    signature.update(f'{code}\t{stamp}\t{raw}\n'.encode())
                    db.execute('INSERT INTO overnight_historical_minute VALUES (?,?,?)', (code, stamp, raw))
        db.commit()
    before = path.read_bytes()
    report['source']['inputId'] = signature.hexdigest()
    replay.write_text(json.dumps(report))
    result = cli.evaluate(path, replay, tmp_path)
    assert result['replayId'] == sha256(replay.read_bytes()).hexdigest()
    assert result['modes']['price']['total']['unknownSix'] == 3
    report['source']['inputId'] = 'different'
    replay.write_text(json.dumps(report))
    with pytest.raises(ValueError, match='Minute source'):
        cli.evaluate(path, replay, tmp_path)
    assert before == path.read_bytes()
