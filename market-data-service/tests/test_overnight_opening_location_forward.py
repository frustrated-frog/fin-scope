from copy import deepcopy
from datetime import timedelta
import json

import pytest

from finscope_market_data.overnight import opening_frozen
from finscope_market_data.overnight import opening_location as location, opening_location_forward as forward
from finscope_market_data.overnight import opening_review, opening_window as window
from test_overnight_opening_frozen import cli, evidence
from test_overnight_opening_update import CODES, DAY, END, START, flow, mixed_opening, opening, outcome, price


def review(auto, through, *, replay=False):
    with auto.service.store.connect() as db:
        return opening_review.report(db, through, count=1, replay=replay)


def test_close_the_quoted_list_before_freezing_and_never_refit_at_review(mixed_opening, evidence):
    auto, now, calls = mixed_opening
    original = calls.copy()
    plan = auto.store.get(window.plan_key(DAY))
    key = forward.key(DAY)
    now[0] = END - timedelta(microseconds=1)
    auto.tick()
    assert auto.store.get(key) is None
    now[0] = END
    auto.tick()
    record = auto.store.get(key)
    assert record['frozenAt'] == END.isoformat() and record['planId'] == plan['fingerprint']
    assert set(record['quoteIds']) == set(CODES) and calls == original
    assert all(d < DAY for d, _ in record['history'])
    assert len(record['history']) == location.LOOKBACK
    group, = record['groups']
    assert group['location']['training'] == 85
    assert len(group['rows']) == len(CODES) and all('actualMove' not in r for r in group['rows'])
    assert 'openingLocationByStock' not in review(auto, END)
    pending, = review(auto, END + timedelta(seconds=1))['openingLocationByStock']
    assert pending['comparison']['quotes'] == len(CODES) and not pending['comparison']['samples']
    with auto.service.store.connect() as db:
        db.execute("""UPDATE overnight_minute SET payload=json_set(payload,'$.close',10.93)
                      WHERE ended_at<? AND substr(ended_at,12,5)='10:00'""", (DAY,))
    now[0] += timedelta(seconds=35)
    window.OpeningWindow(auto.service, auto.store).tick(now[0])
    assert auto.store.get(key) == record
    through = START.replace(hour=11)
    report = review(auto, through)
    group, = report['openingLocationByStock']
    row, = group['days']
    assert row['studyId'] == record['fingerprint'] and row['location'] == record['groups'][0]['location']
    assert row['rows'][0]['cutoffs'] == ['14:30', '14:45']
    check = group['comparison']
    assert check['samples'] == 2
    assert group['verified'] is None
    assert check['location']['vsPrimary']['gain'] == check['location']['correct'] - check['primary']['correct']
    assert 'openingLocationByStock' not in review(auto, through, replay=True)
    assert report['groups'] == evidence['report']['groups']


def test_invalid_and_late_records_cannot_be_counted_even_if_resealed(mixed_opening, evidence):
    auto, now, _ = mixed_opening
    now[0] = END
    auto.tick()
    record = auto.store.get(forward.key(DAY))
    parent, = evidence['evidence']
    plan, quotes = parent['plan'], parent['quotes']
    through = START.replace(hour=11)
    assert forward.verified(record, plan, quotes, through)
    for field, bad in [('planId', 'stale'), ('quoteIds', {}), ('version', 'other'),
                       ('frozenAt', (END - timedelta(seconds=1)).isoformat()),
                       ('frozenAt', (END + timedelta(minutes=5)).isoformat())]:
        changed = {k: v for k, v in record.items() if k != 'fingerprint'}
        changed[field] = bad
        assert not forward.verified(window.seal(changed), plan, quotes, through)
    for mode in ('dates', 'outside', 'result', 'decision'):
        bad = deepcopy(record)
        bad.pop('fingerprint')
        if mode == 'dates':
            bad['history'][-1][0] = DAY
        elif mode == 'outside':
            bad['history'][-1][1]['outside'] = [0, False, 0]
        elif mode == 'result':
            bad['history'][-1][1][CODES[0]][2] = True
        else:
            row = bad['groups'][0]['rows'][0]
            row[location.SELECTED] = not row[location.SELECTED]
        assert not forward.verified(window.seal(bad), plan, quotes, through)
    auto.store.put(forward.key(DAY), window.seal(bad))
    result = review(auto, through)
    assert 'openingLocationByStock' not in result and result['activityQuotaByStock']
    with auto.service.store.connect() as db:
        db.execute('UPDATE overnight_automation_meta SET payload=? WHERE key=?', ('{', forward.key(DAY)))
    assert 'openingLocationByStock' not in review(auto, through)


def test_no_recovery_after_deadline_or_from_incomplete_score(mixed_opening, evidence, monkeypatch):
    auto, now, _ = mixed_opening
    now[0] = END + timedelta(minutes=5)
    auto.tick()
    assert not auto.store.get(forward.key(DAY))
    now[0] = END
    plan = auto.store.get(window.plan_key(DAY))
    item = evidence['evidence'][0]
    quotes = deepcopy(item['quotes'])
    quotes[CODES[0]].pop('liquidityScore')
    assert forward.reserve(plan, quotes, []) is None

    def slow_history(*_):
        now[0] += timedelta(minutes=5)
        return []

    monkeypatch.setattr(forward, 'history', slow_history)
    window.OpeningWindow(auto.service, auto.store).tick(now[0])
    assert not auto.store.get(forward.key(DAY))


def test_missing_quote_and_conflicting_settlements_do_not_get_replaced(mixed_opening, evidence):
    auto, now, _ = mixed_opening
    plan = auto.store.get(window.plan_key(DAY))
    with auto.service.store.connect() as db:
        missing = plan['groups']['14:45']['rows'][-1]['code']
        db.execute('DELETE FROM overnight_automation_meta WHERE key=?', (window.quote_key(DAY, missing),))
        row = plan['groups']['14:45']['rows'][0]
        outcome(db, row['reportId'], DAY + 'T10:00:59', -.2)
        db.execute('INSERT INTO overnight_minute VALUES(?,?,?)',
                   (CODES[0], DAY + 'T10:00:00', price(DAY, '10:00', 13.).model_dump_json()))
    now[0] = END
    auto.tick()
    group, = review(auto, START.replace(hour=11))['openingLocationByStock']
    assert group['comparison']['quotes'] == len(CODES) - 1 and group['comparison']['samples'] == 1
    statuses = {r['code']: r['status'] for r in group['days'][0]['rows']}
    assert statuses[row['code']] == 'CONFLICT' and missing not in statuses
    record = auto.store.get(forward.key(DAY))
    assert json.loads(json.dumps(record, allow_nan=False)) == record
    assert all(d < DAY for d, _ in record['history'])


def test_different_fees_separate_the_same_name_and_only_verified_outcomes_count(evidence):
    item, = evidence['evidence']
    plan, quotes = item['plan'], item['quotes']
    plan = deepcopy(plan)
    plan['groups']['14:45']['costBps'] = 35.
    record = forward.reserve(plan, quotes, [])
    record.update(frozenAt=END.isoformat(), fingerprint='study')
    assert [g['costBps'] for g in record['groups']] == [20., 35.]
    ranked = []
    for group in record['groups']:
        cost = group['costBps']
        rows = [dict(code=r['code'], status='SETTLED', actualMove=1 if cost == 20 else -0.1,
                     cutoffs=['14:30' if cost == 20 else '14:45'], verified=i == 0)
                for i, r in enumerate(group['rows'])]
        ranked.append(dict(costBps=cost, days=[dict(day=DAY, rows=rows)]))
    first, second = forward.by_stock([record], ranked)
    assert first['comparison']['allUp']['correct'] == len(quotes)
    assert first['verified']['allUp']['correct'] == 1
    assert second['comparison']['allNonUp']['correct'] == len(quotes)
    assert second['verified']['allNonUp']['correct'] == 1
    ranked[0]['days'][0]['rows'].pop()
    assert forward.by_stock([record], ranked) == [second]


def test_offline_study_rechecks_sealed_history_and_first_settlements(mixed_opening, evidence, tmp_path):
    auto, now, _ = mixed_opening
    through = START.replace(hour=11)
    with auto.service.store.connect() as db:
        old = opening_frozen.capture(db, through, 1, activity_shift=True)
    assert 'openingLocation' not in cli.evaluate(old)['groups'][0]
    now[0] = END
    auto.tick()
    with auto.service.store.connect() as db:
        inputs = opening_frozen.capture(db, through, 1, activity_shift=True)
    original = deepcopy(inputs)
    result = cli.evaluate(inputs)
    assert inputs == original
    study, = inputs['report']['openingLocationByStock']
    assert result['groups'][0]['openingLocation'] == study
    assert not result['eligible']
    text = cli.markdown(result)
    assert '09:40 后封存' in text and '09:40:00' in text and '只重定中心' in text
    assert '漏涨' in text and '判涨缺价' in text
    snapshot = tmp_path / 'saved.json'
    snapshot.write_text(json.dumps(result, allow_nan=False))
    cli.run(None, tmp_path / 'again', archive=snapshot, activity_shift=True)
    report, = (tmp_path / 'again').glob('*.md')
    assert report.read_text() == text
    bad = deepcopy(inputs)
    bad['evidence'][0]['locationStudy']['history'].pop()
    with pytest.raises(ValueError, match='location study'):
        cli.evaluate(bad)
    bad = deepcopy(inputs)
    bad['evidence'][0].pop('locationStudy')
    with pytest.raises(ValueError, match='Location results'):
        cli.evaluate(bad)
    bad = deepcopy(inputs)
    bad['report']['openingLocationByStock'][0]['comparison']['location']['correct'] += 1
    with pytest.raises(ValueError, match='Location results'):
        cli.evaluate(bad)
