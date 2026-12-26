from copy import deepcopy
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from finscope_market_data.overnight import automation, morning_market_forward as forward
from finscope_market_data.overnight import morning_price_marks, morning_rank_forward, v2_evaluation
from finscope_market_data.overnight.return_distribution import digest
from test_overnight_automation import flow
from test_overnight_morning_market_inputs import DAYS, SIGNAL, dated, fill, stocks
from test_overnight_morning_pool import sample

LATE = datetime.fromisoformat(SIGNAL + 'T14:45:00')
NEXT = LATE + timedelta(days=1)


def pair(signal=SIGNAL, cost=20):
    entries = {}
    for cut, values in [('14:30', [.47] * 3 + [.53] * 3), ('14:45', [.38, .42])]:
        item = sample(cut, day=signal, cost=cost, values=values)
        decision = datetime.fromisoformat(f'{signal}T{cut}')
        item['study'].update(version=v2_evaluation.VERSION, costBps=cost, asOf=decision.isoformat(),
                             morningPriceVersion=morning_price_marks.VERSION,
                             computedAt=(decision + timedelta(seconds=10)).isoformat())
        entries[cut] = item
    return entries


def record(auto, entry, delay=20, status='COMPLETED'):
    day, cut = entry['day'], entry['cutoff']
    at = datetime.fromisoformat(f'{day}T{cut}')
    job = auto.store.claim(f'{day}|TAIL|{cut}', at,
                           dict(phase='PREDICT', mode='TAIL_ENTRY', signalDate=day, cutoff=cut))
    auto.store.finish(job, at + timedelta(seconds=delay), status=status, shadowStudy=entry['study'])


def prepare(auto, directory, monkeypatch):
    auto.service.daily_inputs = SimpleNamespace(directories=[directory])
    with auto.service.store.connect() as db:
        fill(db)
        db.commit()
    path = directory / '20261009.zip'
    path.write_bytes(b'previous')
    dated(path, '2026-10-09T17:00')
    monkeypatch.setattr(forward.inputs.TdxDailyPackageService, 'parse_research_session', lambda raw, day: stocks(20))
    monkeypatch.setattr(morning_rank_forward.continuation_evidence, 'morning_matches', lambda *args: True)
    entries = pair()
    record(auto, entries['14:30'])
    return entries


def capture(auto, entries, at=LATE, seconds=12):
    return forward.capture(auto.service.store, at, entries['14:45']['study'],
                           lambda: at + timedelta(seconds=seconds), auto._package_directories(), automation.SLOTS)


def test_two_windows_keep_both_raw_lists_and_seal_once_without_touching_original(flow, tmp_path, monkeypatch):
    auto, *_ = flow
    entries = prepare(auto, tmp_path, monkeypatch)
    current = entries['14:45']['study']
    before = deepcopy(current)
    times = iter(LATE + timedelta(seconds=d) for d in [10, 11, 12])
    monkeypatch.setattr(auto, 'clock', times.__next__)
    monkeypatch.setattr(automation, 'forward_study', lambda *args: deepcopy(current))
    out = {}
    auto._attach_study(out, LATE, [], [], 20)
    comparison = out['shadowStudy'].pop('morningMarket')
    assert out['shadowStudy'] == before == current
    assert comparison['origin'] == 'FORWARD' and not comparison['eligible']
    assert comparison['status'] == 'APPLIED' and comparison['difference'] == 1
    assert comparison['prior'] is None
    assert comparison['probabilities'] == pytest.approx(
        {'0': .38, '1': .42, '2': .505, '3': .525, '4': .525, '5': .525})
    current['morningMarket'] = comparison
    record(auto, entries['14:45'])
    studies = {cut: item['study'] for cut, item in entries.items()}
    (tmp_path / '20261009.zip').unlink()
    with auto.service.store.connect() as db:
        assert forward.verified(db, SIGNAL, studies, 20) == comparison
        assert forward.previous(db, SIGNAL, 20) is None
        prior = forward.previous(db, str(NEXT.date()), 20)
        assert prior == dict(day=SIGNAL, difference=1, fingerprint=comparison['fingerprint'])
        assert forward.previous(db, str(NEXT.date()), 30) is None


def test_count_survives_missing_quotes_no_settlements_and_new_connection(flow, tmp_path, monkeypatch):
    auto, *_ = flow
    entries = prepare(auto, tmp_path, monkeypatch)
    entries['14:45']['study']['morningMarket'] = capture(auto, entries)
    record(auto, entries['14:45'])
    second = pair(str(NEXT.date()))
    record(auto, second['14:30'])
    result = capture(auto, second, NEXT)
    assert result['status'] == 'MISSING_CONTEXT'
    assert result['prior']['difference'] == result['difference'] == 1
    assert result['probabilities']['2'] == .47
    assert result['context']['gaps'] == ['2026-10-13|SCAN|14:30', '2026-10-13|SCAN|14:45', '2026-10-12|DAILY']


def test_count_limit_keeps_original_probabilities_even_with_complete_inputs(flow, tmp_path, monkeypatch):
    auto, *_ = flow
    entries = prepare(auto, tmp_path, monkeypatch)
    monkeypatch.setattr(forward, 'previous', lambda *args: dict(day=DAYS[-2], difference=18, fingerprint='prior'))
    result = capture(auto, entries)
    assert result['status'] == 'COUNT_LIMIT' and result['difference'] == 18
    assert result['probabilities']['2'] == .47


def test_reject_modified_forecasts_context_and_balance_even_with_new_checksum(flow, tmp_path, monkeypatch):
    auto, *_ = flow
    entries = prepare(auto, tmp_path, monkeypatch)
    value = capture(auto, entries)
    with auto.service.store.connect() as db:
        for field in ('probability', 'balance', 'market', 'late', 'parents', 'cost'):
            studies = {k: deepcopy(v['study']) for k, v in entries.items()}
            item = deepcopy(value)
            if field == 'probability':
                item['probabilities']['2'] = .43
            if field == 'balance':
                item['difference'] += 1
            if field == 'market':
                item['context']['daily']['breadth'] = 0.
            if field == 'late':
                item['sealedAt'] = SIGNAL + 'T14:50:00'
            if field == 'parents':
                item['parents']['14:30'] = 'other'
            if field == 'cost':
                studies['14:30']['costBps'] = 19
            item['fingerprint'] = digest({k: v for k, v in item.items() if k != 'fingerprint'})
            studies['14:45']['morningMarket'] = item
            with pytest.raises(ValueError):
                forward.verified(db, SIGNAL, studies, 20)


@pytest.mark.parametrize('defect', ['balance', 'timestamp', 'cost'])
def test_corrupt_predecessor_does_not_reset_the_budget(flow, tmp_path, monkeypatch, defect):
    auto, *_ = flow
    entries = prepare(auto, tmp_path, monkeypatch)
    item = capture(auto, entries)
    if defect == 'balance':
        item['difference'] = 0
    if defect == 'timestamp':
        item['sealedAt'] = SIGNAL + 'T14:46:00'
    if defect == 'cost':
        entries['14:45']['study']['costBps'] = 30
    entries['14:45']['study']['morningMarket'] = item
    record(auto, entries['14:45'])
    with auto.service.store.connect() as db:
        with pytest.raises(ValueError, match='previous market'):
            forward.previous(db, str(NEXT.date()), 20)


def test_late_capture_or_job_has_no_effect_on_primary_or_next_count(flow, tmp_path, monkeypatch):
    auto, *_ = flow
    entries = prepare(auto, tmp_path, monkeypatch)
    assert capture(auto, entries, seconds=300) is None
    assert capture(auto, entries, seconds=9) is None
    entry = entries['14:45']
    entry['study']['morningMarket'] = capture(auto, entries)
    record(auto, entry, delay=300)
    with auto.service.store.connect() as db:
        stored = v2_evaluation.frozen(db, NEXT)[SIGNAL, '14:45']
        assert stored['morningMarketError'] == 'INVALID_WINDOW' and 'morningMarket' not in stored
        assert 'morningMove' in stored and 'morningPool' in stored
        assert forward.previous(db, str(NEXT.date()), 20) is None


def test_no_early_window_and_exception_leave_the_base_intact(flow, tmp_path, monkeypatch):
    auto, *_ = flow
    auto.service.daily_inputs = SimpleNamespace(directories=[tmp_path])
    entries = pair()
    assert capture(auto, entries) is None
    record(auto, entries['14:30'], delay=300)
    assert capture(auto, entries) is None
    current = entries['14:45']['study']
    monkeypatch.setattr(auto, 'clock', lambda: LATE + timedelta(seconds=10))
    monkeypatch.setattr(automation, 'forward_study', lambda *args: deepcopy(current))

    def unavailable(*args):
        raise ValueError('broken data')

    monkeypatch.setattr(forward, 'capture', unavailable)
    out = {}
    auto._attach_study(out, LATE, [], [], 20)
    assert out['shadowStudy'].pop('morningMarketError') == 'ValueError'
    assert out['shadowStudy'] == current
