from copy import deepcopy
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from finscope_market_data.overnight import morning_pool, morning_price_marks as marks
from finscope_market_data.overnight.action_verification import ActionVerificationStore
from finscope_market_data.overnight.automation import OvernightAutomation
from finscope_market_data.overnight.models import MinuteBar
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
