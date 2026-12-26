from copy import deepcopy
from datetime import datetime, timedelta
import json
from types import SimpleNamespace

import pytest

from finscope_market_data.overnight import morning_pool, morning_price_marks as marks
from finscope_market_data.overnight.action_verification import ActionVerificationStore
from finscope_market_data.overnight.automation import OvernightAutomation
from finscope_market_data.overnight.capture import OvernightCapture
from finscope_market_data.overnight.models import MinuteBar
from finscope_market_data.overnight.opening_window import plan_key
from finscope_market_data.overnight.provider import MinuteBatch
from finscope_market_data.overnight.return_distribution import digest
from finscope_market_data.overnight.service import OvernightService
from finscope_market_data.providers.baostock_actions import BaostockActionProvider
from test_overnight_automation import flow
from test_overnight_morning_pool import DAY, sample


TARGET_DAY = '2026-09-11'
DUE = datetime.fromisoformat(TARGET_DAY + 'T10:00:20')
LATER = DUE + timedelta(seconds=1)


def publish(auto, cut='14:30', *, cost=20, versioned=True, seconds=1, code=None):
    entry = sample(cut, cost=cost)
    start = datetime.fromisoformat(f'{DAY}T{cut}')
    computed = start + timedelta(seconds=seconds)
    study = entry['study']
    if code:
        morning = study['morningMove']
        morning['rows'][0]['code'] = code
        morning.pop('fingerprint')
        morning['fingerprint'] = digest(morning)
        study['morningPool'] = morning_pool.freeze(morning)
        entry['selectionReview']['morningId'] = morning['fingerprint']
        entry['selectionReview']['calibration'][0]['code'] = code
    if versioned:
        study['morningPriceVersion'] = marks.VERSION
    study['computedAt'] = computed.isoformat()
    job = auto.store.claim(f'{DAY}|TAIL|{cut}', start,
                           dict(phase='PREDICT', signalDate=DAY, cutoff=cut, mode='TAIL_ENTRY'))
    auto.store.finish(job, computed, status='COMPLETED', shadowStudy=study)
    return entry


def tape(close=10.2, source='SINA_5M_RAW', *, day=TARGET_DAY):
    bars = [MinuteBar(ended_at=f'{day}T{stamp}', open=x, high=x, low=x, close=x, amount=100.)
            for stamp, x in [('09:35', 10.), ('10:00', close)]]
    return MinuteBatch(bars, source, [])


def review(auto, entries, through=LATER):
    with auto.service.store.connect() as db:
        return morning_pool.review(entries, db=db, through=through)


def test_daily_prices_use_the_same_response_and_no_opening_plan_or_fill_is_required(flow):
    auto, now, calls, _ = flow
    ActionVerificationStore(auto.service.store)
    early = publish(auto)
    late = publish(auto, '14:45')
    late['selectionReview']['calibration'][1]['actual'] = None
    now[0] = DUE
    auto.opening.freeze_marks(DUE, {'0': tape(10.), '1': tape(), 'unlisted': tape()})
    assert not calls and not auto.store.get(marks.key(TARGET_DAY, 'unlisted'))
    stored = auto.store.get(marks.key(TARGET_DAY, '1'))
    assert stored['parents'] == {e['cutoff']: e['study']['morningPool']['fingerprint'] for e in [early, late]}
    assert 'priceCheck' not in review(auto, [early, late], DUE)[0]
    now[0] = LATER
    restarted = OvernightAutomation(auto.service, auto.scanner)
    restarted.opening.freeze_marks(LATER, {'1': tape(9.8)})
    assert auto.store.get(marks.key(TARGET_DAY, '1')) == stored
    combined, = review(auto, [late, early], LATER + timedelta(seconds=1))
    assert combined['samples'] == 5 and combined['missing'] == 1
    prices = combined['priceCheck']
    assert prices['forecasts'] == 6 and prices['samples'] == prices['onePrice'] == 2
    assert prices['missing'] == 4 and prices['withoutTradeLabel'] == prices['directionChanges'] == 1
    assert prices['collecting'] == 4
    assert all(r.get('collecting', False) == (r['status'] == 'NO_MARK') for r in prices['rows'])
    closed = review(auto, [late, early], DUE.replace(hour=11, minute=30, second=0))[0]['priceCheck']
    assert closed['collecting'] == 0 and closed['missing'] == 4
    assert closed['scores'] == prices['scores']
    assert prices['scores']['base']['hits'] == 1
    assert prices['scores']['trial']['correct'] == 0
    assert prices['verifiedScores'] == {} and prices['verified'] == 0
    assert all(r['cutoff'] == '14:45' and r['targetDay'] == TARGET_DAY for r in prices['rows'])
    assert prices['rows'][0]['up'] is False
    assert prices['rows'][1]['up'] is True and prices['rows'][1]['source'] == 'SINA_5M_RAW'


def test_existing_settlement_request_supplies_independent_prices_without_an_entry_or_action_table(flow):
    auto, now, calls, _ = flow
    code = '600001.SH'
    entry = publish(auto, code=code)
    entry['selectionReview']['calibration'][0]['actual'] = None

    def fetch(name, at):
        calls.append((name, at))
        return tape()

    now[0] = DUE
    service = OvernightService(auto.service.store, SimpleNamespace(fetch=fetch), auto.service.clock)
    request = dict(instrumentCode=code, signalDate=DAY, cutoff='14:30', mode='TAIL_ENTRY')
    report = dict(instrumentCode=code, id=f'{DAY}-14:30-0', request=request)
    service.refresh_reports([report], DUE, on_fresh=auto.opening.freeze_marks)
    assert calls == [(code, DUE)]
    with auto.service.store.connect() as db:
        reason, = db.execute("SELECT json_extract(payload,'$.missingReasons[0]') FROM overnight_outcome").fetchone()
        assert reason == 'ENTRY_DATA_MISSING'
    price = review(auto, [entry])[0]['priceCheck']
    assert price['withoutTradeLabel'] == price['samples'] == 1
    assert price['verified'] == 0 and price['scores']['base']['correct'] == 1


def test_price_verification_only_uses_visible_actions_and_excludes_known_ex_dates(flow):
    auto, now, _, _ = flow
    actions = ActionVerificationStore(auto.service.store)
    early, late = publish(auto), publish(auto, '14:45', cost=10)
    now[0] = DUE
    auto.opening.freeze_marks(DUE, {'0': tape(), '1': tape(9.99, 'EASTMONEY_5M_RAW')})
    received = datetime(2026, 9, 12, 10)
    for code in ['0', '1']:
        actions.save(dict(instrumentCode=code, source=BaostockActionProvider.source, status='COVERED',
                          fromDate=DAY, throughDate=TARGET_DAY, exDates=[TARGET_DAY] if code == '1' else []), received)
    old = review(auto, [late, early], received)
    assert [group['costBps'] for group in old] == [10, 20]
    assert all(g['priceCheck']['samples'] == 2 and g['priceCheck']['verified'] == 0 for g in old)
    for g in review(auto, [late, early], received + timedelta(microseconds=1)):
        report = g['priceCheck']
        assert report['exDates'] == report['verified'] == report['samples'] == 1
        assert report['verifiedScores']['base']['correct'] == 1
        assert report['rows'][0]['cutoff'] == ('14:45' if g['costBps'] == 10 else '14:30')


def test_no_combining_sources_pre_maturity_snapshots_or_partial_marks(flow):
    auto, now, _, _ = flow
    entry = publish(auto)
    now[0] = DUE
    auto.opening.freeze_marks(DUE - timedelta(microseconds=1), {'0': tape()})
    opening = tape()
    opening.pop()
    closing = tape()
    closing.pop(0)
    duplicated = tape()
    duplicated.append(duplicated[0])
    zero = tape()
    zero[0] = zero[0].model_copy(update={'amount': 0})
    auto.opening.freeze_marks(DUE, {'0': opening, '1': tape(source='ARCHIVE'), '2': duplicated,
                                    '3': zero, '4': tape(day=DAY)})
    auto.opening.freeze_marks(DUE, {'0': closing})
    now[0] = DUE.replace(hour=11, minute=30, second=0)
    auto.opening.freeze_marks(DUE, {'5': tape()})
    prices = review(auto, [entry], now[0])[0]['priceCheck']
    assert prices['samples'] == prices['invalid'] == 0 and prices['missing'] == 6


def test_old_late_or_unlinked_studies_cannot_supply_morning_marks(flow):
    auto, now, _, _ = flow
    older = publish(auto, versioned=False)
    publish(auto, '14:45', seconds=300)
    now[0] = DUE
    auto.opening.freeze_marks(DUE, {'0': tape()})
    assert not auto.store.get(marks.key(TARGET_DAY, '0'))
    assert 'priceCheck' not in review(auto, [older])[0]
    replay = deepcopy(older)
    replay['study']['origin'] = 'REPLAY'
    assert not review(auto, [replay])


@pytest.mark.parametrize('field', ['fingerprint', 'parent', 'code', 'clock', 'source', 'stamp'])
def test_corrupt_mark_or_late_trial_never_reactivates_the_earlier_forecast(flow, field):
    auto, now, _, _ = flow
    early, late = publish(auto), publish(auto, '14:45')
    now[0] = DUE
    auto.opening.freeze_marks(DUE, {'0': tape()})
    key = marks.key(TARGET_DAY, '0')
    saved = auto.store.get(key)
    if field == 'parent':
        del saved['parents']['14:45']
    elif field == 'code':
        saved['code'] = '1'
    elif field == 'source':
        saved['source'] = 'CACHED'
    elif field == 'clock':
        saved['requestedAt'] = (DUE - timedelta(seconds=1)).isoformat()
    elif field == 'stamp':
        saved['first']['ended_at'] = TARGET_DAY + 'T09:40:00'
    saved.pop('fingerprint')
    saved['fingerprint'] = 'bad' if field == 'fingerprint' else digest(saved)
    auto.store.put(key, saved)
    result = review(auto, [late, early])[0]['priceCheck']
    assert result['invalid'] == 1 and result['samples'] == 0
    late['study']['morningPool']['rows'][0]['probability'] = .01
    assert 'priceCheck' not in review(auto, [late, early])[0]


def register(auto, code='600001.SH', cut='14:30', **options):
    entry = publish(auto, cut, code=code, **options)
    identifier = entry['study']['morningMove']['rows'][0]['reportId']
    request = dict(instrumentCode=code, signalDate=DAY, mode='TAIL_ENTRY', cutoff=cut, costBps=20)
    report = dict(**request, request=request, id=identifier, targetDate=TARGET_DAY, evidenceKind='FORWARD')
    with auto.service.store.connect() as db:
        db.execute('INSERT INTO overnight_prediction VALUES(?,?,?,?,?)',
                   (identifier, identifier, f'{DAY}T{cut}:00', json.dumps(report), '[]'))
    return entry, report


def test_tail_reports_share_one_priority_refresh_without_an_opening_plan_or_quote(flow):
    auto, now, calls, _ = flow
    early, report = register(auto)
    late, later = register(auto, cut='14:45')
    premature = DUE - timedelta(seconds=11)
    for identifier in (report['id'], later['id']):
        auto.service.store.outcome(identifier, premature, dict(quoteRefreshAt=premature.isoformat(),
                                   targets=[dict(target='10:00', actualNetReturn=.01)]))

    def fetch(code, at):
        calls.append((code, at))
        return tape()

    service = OvernightService(auto.service.store, SimpleNamespace(fetch=fetch), auto.service.clock)
    now[0] = DUE
    assert not auto.opening.pending_exits(premature)
    assert len(auto.opening.pending_exits(DUE)) == 2
    OvernightCapture(service, auto.opening).tick()
    assert calls == [('600001.SH', DUE)]
    restarted = OvernightAutomation(service, auto.scanner)
    assert not restarted.opening.pending_exits(LATER)
    with service.store.connect() as db:
        assert db.execute('SELECT count(*) FROM overnight_outcome').fetchone()[0] == 4
    price = review(auto, [early, late])[0]['priceCheck']
    assert price['samples'] == 1 and price['rows'][0]['cutoff'] == '14:45'


def test_both_priorities_obey_one_retry_budget_and_ignore_incomplete_prices(flow, monkeypatch):
    auto, now, calls, _ = flow
    _, report = register(auto)
    key = (report['id'], report['instrumentCode'], report['cutoff'])
    monkeypatch.setattr(auto.opening, '_opening_exits', lambda *args: {key: False})

    def fetch(code, at):
        calls.append(code)
        batch = tape()
        batch.pop(0)
        return batch

    service = OvernightService(auto.service.store, SimpleNamespace(fetch=fetch), auto.service.clock)
    now[0] = DUE
    for _ in range(3):
        assert len(auto.opening.pending_exits(now[0])) == 1
        OvernightCapture(service, auto.opening).tick()
        now[0] += timedelta(seconds=119)
        assert not auto.opening.pending_exits(now[0])
        now[0] += timedelta(seconds=1)
    assert calls == ['600001.SH'] * 3
    assert not auto.store.get(marks.key(TARGET_DAY, report['instrumentCode']))
    assert not OvernightAutomation(service, auto.scanner).opening.pending_exits(now[0])


@pytest.mark.parametrize('damage', ['prior', 'replay', 'cutoff', 'binding', 'clock', 'request', 'wrongDay'])
def test_bad_early_report_and_damaged_opening_plan_do_not_block_the_later_cut(flow, damage):
    auto, now, _, _ = flow
    _, report = register(auto, versioned=damage != 'prior')
    late, later = register(auto, '600002.SH', '14:45')
    job = auto.store.job(f'{DAY}|TAIL|14:30')
    study = job['shadowStudy']
    if damage == 'replay':
        study['origin'] = 'REPLAY'
    elif damage == 'cutoff':
        job['cutoff'] = '14:45'
    elif damage == 'binding':
        study['morningPool']['rows'][0]['reportId'] = later['id']
    elif damage == 'clock':
        del study['computedAt']
    elif damage == 'request':
        report['request']['instrumentCode'] = '600003.SH'
    elif damage == 'wrongDay':
        report['targetDate'] = DAY
    with auto.service.store.connect() as db:
        db.execute('UPDATE overnight_automation_job SET payload=? WHERE key=?', (json.dumps(job), job['key']))
        db.execute('UPDATE overnight_prediction SET payload=? WHERE id=?', (json.dumps(report), report['id']))
    auto.store.put(plan_key(TARGET_DAY), {'model': 'damaged', 'cohortModel': 'invalid'})
    now[0] = DUE
    assert auto.opening.pending_exits(DUE) == [later]
    assert not auto.opening.pending_exits(DUE.replace(hour=11, minute=30))
    auto.opening.freeze_marks(DUE, {'600002.SH': tape()})
    assert not auto.opening.pending_exits(LATER)
    assert review(auto, [late])[0]['priceCheck']['samples'] == 1
