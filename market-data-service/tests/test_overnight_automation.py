from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from finscope_market_data.overnight.automation import OvernightAutomation
from finscope_market_data.overnight.automation_models import AutomationContext
from finscope_market_data.overnight.scanner import OvernightCandidateScanner
from finscope_market_data.overnight.store import OvernightStore
from finscope_market_data.providers.base import ProviderError


@pytest.fixture
def flow(tmp_path):
    now = [datetime(2026, 9, 21, 14, 20)]
    calls = []
    scans = []
    def generate(request, freeze_all, settle_cached, cohort):
        assert not settle_cached
        assert cohort == 'AUTOMATIC'
        calls.append(request)
        return {'id': request.instrument_code, 'status': 'INSUFFICIENT_DATA',
                'evidenceKind': 'FORWARD', 'warnings': ['样本不足']}
    def scan(at, limit):
        scans.append(at)
        return {'candidates': [{'instrumentCode': '605058.SH', 'instrumentName': '澳弘电子'}]}
    service = SimpleNamespace(store=OvernightStore(tmp_path / 'auto.db'), clock=lambda: now[0], generate=generate)
    auto = OvernightAutomation(service, SimpleNamespace(scan=scan))
    return auto, now, calls, scans


def test_discovers_without_a_manual_list_and_freezes_at_each_cutoff(flow):
    auto, now, calls, scans = flow
    auto.tick()
    assert len(scans) == 1 and not calls
    now[0] = now[0].replace(minute=30, second=20)
    auto.tick()
    auto.tick()
    assert len(calls) == 1 and calls[0].cutoff == '14:30'
    now[0] = now[0].replace(minute=40)
    auto.tick()
    now[0] = now[0].replace(minute=45, second=20)
    auto.tick()
    assert [call.cutoff for call in calls] == ['14:30', '14:45']
    assert all(call.mode == 'TAIL_ENTRY' for call in calls)
    assert auto.store.job('2026-09-21|TAIL|14:30')['results'][0]['status'] == 'INSUFFICIENT_DATA'


@pytest.mark.parametrize('prepare,cutoff', [(20, 30), (40, 45)])
def test_tail_waits_for_bar_revisions_without_changing_scan_or_deadline(flow, prepare, cutoff):
    auto, now, calls, scans = flow
    now[0] = now[0].replace(minute=prepare)
    auto.tick()
    before = auto.store.job(f'2026-09-21|SCAN|14:{cutoff}')
    key = f'2026-09-21|TAIL|14:{cutoff}'
    decision = now[0].replace(minute=cutoff)
    for delta in (timedelta(), timedelta(seconds=19, microseconds=999999)):
        now[0] = decision + delta
        auto.tick()
        assert auto.store.job(key) is None and not calls
    restarted = OvernightAutomation(auto.service, auto.scanner)
    now[0] = decision + timedelta(seconds=20)
    restarted.tick()
    auto.tick()
    job = auto.store.job(key)
    assert job['startedAt'] == job['quoteNotBefore'] == now[0].isoformat()
    assert job['snapshotAt'] == before['snapshotAt'] and job['candidates'] == before['candidates']
    assert len(calls) == 1 and calls[0].cutoff == decision.strftime('%H:%M')
    assert len([s for s in scans if s.minute == prepare]) == 1


def test_tail_waking_late_during_quote_delay_does_not_extend_the_deadline(flow):
    auto, now, calls, _ = flow
    auto.tick()
    now[0] = now[0].replace(minute=30, second=15)
    auto.tick()
    now[0] = now[0].replace(minute=35, second=0)
    auto.tick()
    job = auto.store.job('2026-09-21|TAIL|14:30')
    assert not calls and job['status'] == 'MISSED' and job['reasonCode'] == 'PREDICTION_WINDOW_EXPIRED'


def test_automation_evaluates_wider_pool_and_keeps_every_frozen_result(flow):
    auto, now, calls, _ = flow
    limits = []
    def scan(at, limit):
        limits.append(limit)
        return {'candidates': [{'instrumentCode': f'600{i:03}.SH'} for i in range(limit)]}
    auto.scanner.scan = scan
    auto.tick()
    assert limits == [18]
    now[0] = now[0].replace(minute=30, second=20)
    auto.tick()
    job = auto.store.job('2026-09-21|TAIL|14:30')
    assert len(calls) == len(job['results']) == 18
    assert job['displayLimit'] == 6
    assert job['attemptedCount'] == 18


def test_summary_keeps_latest_windows_per_mode_without_reading_diagnostics(flow, monkeypatch):
    auto, now, _, _ = flow
    holding = {'signalDate': '2026-09-18', 'mode': 'AFTER_CLOSE_HOLDING', 'phase': 'PREDICT'}
    auto.store.claim('prior-holding', now[0], holding)
    auto.store.claim('prior-tail', now[0], {**holding, 'mode': 'TAIL_ENTRY'})
    auto.tick()
    now[0] = now[0].replace(minute=30, second=20)
    auto.tick()
    monkeypatch.setattr(auto.service.store, 'coverage', lambda *_: pytest.fail('summary scanned minute history'))
    monkeypatch.setattr(auto.service, 'joint', SimpleNamespace(status=lambda *_: pytest.fail('summary loaded models')), raising=False)
    summary = auto.status(summary=True)
    assert 'history' not in summary and 'joint' not in summary
    jobs = {job['key']: job for job in summary['jobs']}
    assert set(jobs) == {'prior-holding', '2026-09-21|SCAN|14:30', '2026-09-21|TAIL|14:30'}
    assert jobs['2026-09-21|TAIL|14:30']['results'][0]['instrumentCode'] == '605058.SH'


def test_performance_skips_archive_diagnostics_and_shares_only_past_comparisons(flow, monkeypatch, tmp_path):
    auto, now, _, _ = flow
    auto.factor_directory = tmp_path
    auto.service.daily_inputs = SimpleNamespace(directories=[tmp_path])
    calls = []

    def audit(store, directories, through):
        calls.append(through)
        return {'through': through.isoformat()}

    def unused(*args, **kwargs):
        pytest.fail('performance request scanned unrelated diagnostics')

    monkeypatch.setattr('finscope_market_data.overnight.automation.pool_dashboard', audit)
    with monkeypatch.context() as isolated:
        isolated.setattr(auto.service.store, 'coverage', unused)
        isolated.setattr(auto.service.store, 'archive_summary', unused)
        isolated.setattr(auto.store, 'jobs', unused)
        result = auto.status(performance=True)
    assert result['jobs'] == []
    assert set(result['history']) == {'quantFactorComparison'}
    full = auto.status()['history']
    assert 'coverage' in full and 'archive' in full
    assert result['history']['quantFactorComparison'] == full['quantFactorComparison']
    assert calls == [now[0]]
    now[0] -= timedelta(seconds=1)
    earlier = auto.status(performance=True)['history']['quantFactorComparison']
    assert earlier['poolAudit']['through'] == now[0].isoformat()
    now[0] += timedelta(seconds=65)
    assert auto.status(performance=True)['history']['quantFactorComparison'] != earlier
    assert len(calls) == 3


def test_rankings_skip_slow_pool_and_share_a_consistent_report_cutoff(flow, monkeypatch, tmp_path):
    auto, now, _, _ = flow
    auto.factor_directory = tmp_path
    auto.service.daily_inputs = SimpleNamespace(directories=[tmp_path])
    calls = []
    started = now[0]

    def audit(store, directories, through):
        assert not auto._evaluation_lock.locked()
        calls.append(through)
        if through > started:
            raise ValueError('invalid archive')
        return {'through': through.isoformat()}

    monkeypatch.setattr('finscope_market_data.overnight.automation.pool_dashboard', audit)
    fast = auto.status(performance=True, include_pool=False)['history']['quantFactorComparison']
    assert fast['poolAuditDeferred'] and 'poolAudit' not in fast and not calls
    now[0] += timedelta(seconds=10)
    full = auto.status(performance=True)['history']['quantFactorComparison']
    assert 'poolAuditDeferred' not in full and full['poolAudit']['through'] == started.isoformat()
    assert auto.status(performance=True)['history']['quantFactorComparison'] == full
    assert fast == auto.status(performance=True, include_pool=False)['history']['quantFactorComparison']
    assert 'poolAudit' not in fast and calls == [started]
    now[0] += timedelta(minutes=1)
    assert auto.status(performance=True)['history']['quantFactorComparison']['poolAuditError'] == 'ValueError'
    later = auto.status(performance=True, include_pool=False)['history']['quantFactorComparison']
    assert 'poolAuditError' not in later and calls == [started, now[0]]


def test_expanded_pool_does_not_generate_after_window_deadline(flow):
    auto, now, calls, _ = flow
    from finscope_market_data.overnight.models import OvernightRequest
    now[0] = now[0].replace(minute=35)
    result = auto._generate(OvernightRequest(instrument_code='605058.SH', signal_date=now[0].date(),
        mode='TAIL_ENTRY', cutoff='14:30', cost_bps=20))
    assert result['status'] == 'MISSED'
    assert not calls


def test_job_keeps_frozen_direction_even_when_report_leaves_recent_archive(flow):
    auto, now, _, _ = flow
    direction = {'protocol': 'test', 'target': 'NEXT_SESSION_CLOSE_VS_DECISION_PRICE', 'status': 'SHADOW',
                 'selectedModel': 'SHAPE_TREE', 'upProbability': .61, 'validated': False,
                 'referenceAt': '2026-09-21T14:30:00', 'referencePrice': 12.5,
                 'historical': {'privateLargeAudit': 123}}
    auto.service.generate = lambda *args, **kwargs: {'id': 'frozen', 'status': 'WATCH', 'evidenceKind': 'FORWARD',
        'warnings': [], 'closeDirection': direction}
    auto.tick()
    now[0] = now[0].replace(minute=30, second=20)
    auto.tick()
    result = auto.store.job('2026-09-21|TAIL|14:30')['results'][0]
    assert result['direction']['upProbability'] == .61
    assert result['direction']['referencePrice'] == 12.5
    assert 'historical' not in result['direction']


def test_restart_retains_claims_and_records_downtime_without_late_predictions(flow):
    auto, now, calls, scans = flow
    auto.tick()
    now[0] = datetime(2026, 9, 22, 16)
    restarted = OvernightAutomation(auto.service, auto.scanner)
    restarted.tick()
    assert not calls and len(scans) == 1
    assert len([j for j in restarted.store.jobs() if j['status'] == 'MISSED']) == 5
    assert restarted.store.job('2026-09-21|HOLDING|MISSED')['mode'] == 'AFTER_CLOSE_HOLDING'
    restarted.tick()
    assert len(restarted.store.jobs()) == 6


def test_starting_at_cutoff_does_not_use_a_later_market_scan(flow):
    auto, now, calls, scans = flow
    now[0] = now[0].replace(minute=31)
    auto.tick()
    assert not scans and not calls
    assert auto.store.job('2026-09-21|TAIL|14:30')['status'] == 'MISSED'
    assert auto.status()['nextTailAt'] == '2026-09-21T14:45:00'


def test_holiday_status_names_the_next_real_session(flow):
    auto, now, _, _ = flow
    now[0] = datetime(2026, 10, 4, 16)
    state = auto.status()
    assert state['calendarAvailable'] and not state['tradingDay']
    assert state['nextTailAt'] == '2026-10-08T14:30:00'


def test_slow_scan_cannot_be_promoted_to_a_predecision_snapshot(flow):
    auto, now, calls, _ = flow
    def scan(at, limit):
        now[0] = now[0].replace(minute=31)
        return {'candidates': [{'instrumentCode': '605058.SH'}]}
    auto.scanner.scan = scan
    auto.tick()
    auto.tick()
    assert not calls
    assert auto.store.job('2026-09-21|SCAN|14:30')['status'] == 'MISSED'


@pytest.mark.parametrize('at', [datetime(2026, 10, 5, 14, 20), datetime(2027, 1, 5, 14, 20)])
def test_holidays_and_unverified_calendar_never_scan(flow, at):
    auto, now, calls, scans = flow
    now[0] = at
    auto.tick()
    assert not calls and not scans and not auto.store.jobs()


def test_disabled_automation_does_not_scan(flow):
    auto, _, calls, scans = flow
    auto.sync_context(AutomationContext(enabled=False))
    auto.tick()
    assert not calls and not scans


def context(**kwargs):
    return AutomationContext(positions=[{'instrumentCode': '605058.SH', 'quantity': 100,
        'averageCost': 20, 'openedOn': '2026-09-21', **kwargs}])


def test_after_close_requires_fresh_real_ledger_and_keeps_cost_and_idempotency(flow):
    auto, now, calls, _ = flow
    auto.sync_context(context())
    now[0] = datetime(2026, 9, 21, 15, 10)
    auto.tick()
    assert not calls and auto.status()['holdingStatus'] == 'WAITING_LEDGER'
    auto.sync_context(context())
    auto.tick()
    auto.tick()
    assert len(calls) == 1
    assert calls[0].mode == 'AFTER_CLOSE_HOLDING' and calls[0].cutoff == '15:00'
    assert calls[0].cost_basis == 20 and calls[0].quantity == 100
    assert calls[0].cost_bps == 10
    auto.sync_context(context(quantity=200))
    auto.tick()
    assert len(calls) == 2 and calls[-1].quantity == 200


def test_invalid_position_does_not_block_other_positions_or_fabricate_cost(flow):
    auto, now, calls, _ = flow
    now[0] = datetime(2026, 9, 21, 15, 10)
    auto.sync_context(AutomationContext(positions=[
        {'instrumentCode': '605058.SH', 'quantity': 100, 'averageCost': 0, 'openedOn': '2026-09-21'},
        {'instrumentCode': '600001.SH', 'quantity': 100, 'averageCost': 15, 'openedOn': '2026-09-21'}]))
    auto.tick()
    assert [r.instrument_code for r in calls] == ['600001.SH']
    assert any(j['status'] == 'SKIPPED' for j in auto.store.jobs())


def test_job_lease_prevents_duplicate_execution_and_late_worker_overwrite(flow):
    auto, now, _, _ = flow
    first = auto.store.claim('one', now[0], {})
    assert auto.store.claim('one', now[0], {}) is None
    now[0] += timedelta(minutes=11)
    second = auto.store.claim('one', now[0], {})
    auto.store.finish(second, now[0], status='COMPLETED')
    auto.store.finish(first, now[0], status='FAILED')
    assert auto.store.job('one')['status'] == 'COMPLETED'
    assert auto.store.claim('one', now[0], {}) is None


def test_failed_scan_retries_with_a_bounded_budget(flow):
    auto, now, calls, _ = flow
    scans = []
    def fail(*args):
        scans.append(1)
        raise ValueError('upstream unavailable')
    auto.scanner.scan = fail
    for minute in (20, 20, 21, 22, 23):
        now[0] = now[0].replace(minute=minute)
        auto.tick()
    assert len(scans) == 3 and not calls
    assert auto.store.job('2026-09-21|SCAN|14:30')['status'] == 'FAILED'


@pytest.mark.parametrize('start,cutoff', [(20, 30), (40, 45)])
def test_transient_feed_failure_reserves_last_scan_until_quotes_can_reach_decision(flow, start, cutoff):
    auto, now, calls, scans = flow
    original = auto.scanner.scan
    failed = []

    def scan(at, limit):
        if len(failed) < 2:
            failed.append(at)
            raise ProviderError('TIMEOUT', 'private upstream response')
        return original(at, limit)

    auto.scanner.scan = scan
    key = f'2026-09-21|SCAN|14:{cutoff}'
    for minute in (start, start + 1):
        now[0] = now[0].replace(minute=minute)
        auto.tick()
    scheduled = now[0].replace(minute=cutoff - 3)
    record = auto.store.job(key)
    assert record['attempts'] == 2 and record['retryAfter'] == scheduled.isoformat()
    assert record['errorType'] == 'TIMEOUT' and 'private' not in str(record)
    restarted = OvernightAutomation(auto.service, auto.scanner)
    now[0] = scheduled - timedelta(seconds=1)
    restarted.tick()
    assert not scans and not calls
    now[0] = scheduled
    restarted.tick()
    restarted.tick()
    recovered = restarted.store.job(key)
    assert recovered['attempts'] == 3 and recovered['status'] == 'COMPLETED'
    assert recovered['snapshotAt'] == scheduled.isoformat() and len(scans) == 1
    now[0] = now[0].replace(minute=cutoff, second=20)
    restarted.tick()
    assert len(calls) == 1 and calls[0].cutoff == f'14:{cutoff}'


def test_reserved_retry_cannot_start_after_a_clock_jump_to_decision(flow):
    auto, now, calls, scans = flow

    def unavailable(at, limit):
        scans.append(at)
        raise ProviderError('TIMEOUT', 'unavailable')

    auto.scanner.scan = unavailable
    for minute in (20, 21, 22, 26, 30):
        now[0] = now[0].replace(minute=minute)
        auto.tick()
    assert len(scans) == 2 and not calls
    assert auto.store.job('2026-09-21|TAIL|14:30')['status'] == 'MISSED'


def test_one_failed_stock_does_not_block_the_remaining_candidates(flow):
    auto, now, _, _ = flow
    auto.scanner.scan = lambda at, limit: {'candidates': [{'instrumentCode': '605058.SH'}, {'instrumentCode': '600001.SH'}]}
    generate = auto.service.generate
    def isolated(request, **kwargs):
        if request.instrument_code == '605058.SH':
            raise ValueError('bad upstream')
        return generate(request, **kwargs)
    auto.service.generate = isolated
    auto.tick()
    now[0] = now[0].replace(minute=30, second=20)
    auto.tick()
    job = auto.store.job('2026-09-21|TAIL|14:30')
    assert job['status'] == 'NO_PREDICTION'
    assert job['predictionCount'] == 0
    assert [r['status'] for r in job['results']] == ['FAILED', 'INSUFFICIENT_DATA']


def quote(code='605058', **kwargs):
    return {'f12': code, 'f14': '澳弘电子', 'f2': 23, 'f3': 5, 'f6': 200_000_000,
            'f10': 2, 'f15': 23.2, 'f16': 20, 'f17': 21,
            'f124': datetime(2026, 9, 21, 14, 20, tzinfo=ZoneInfo('Asia/Shanghai')).timestamp(), **kwargs}


def test_backup_scan_preserves_freshness_and_does_not_invent_volume_ratio():
    import pandas as pd
    now = datetime(2026, 9, 21, 14, 20)
    frame = pd.DataFrame([{'code': 'sh605058', 'name': '澳弘电子', 'trade': 23, 'change_pct': 5,
        'amount': 200_000_000, 'high': 23.2, 'low': 20, 'open': 21,
        'observed_at': now.replace(tzinfo=ZoneInfo('Asia/Shanghai'))}])
    scanner = OvernightCandidateScanner(fallback=SimpleNamespace(fetch=lambda day: frame), clock=lambda: now)
    async def unavailable():
        raise ValueError('upstream disconnected')
    scanner._quotes = unavailable
    result = scanner.scan(now, 6)
    assert result['sourceCode'] == 'TENCENT_LIVE'
    assert result['candidates'][0]['volumeRatio'] is None
    assert result['candidates'][0]['selectionLane'] == 'PRICE_STRENGTH'
    assert result['observations'][0]['ruleRejectionReasons'] == ['MISSING_VOLUME_RATIO']
    frame.loc[0, 'observed_at'] -= timedelta(days=1)
    with pytest.raises(ValueError, match='时间戳'):
        scanner.scan(now, 6)


def test_backup_scan_uses_price_strength_and_retains_exploration():
    rows = [quote(f'600{i:03}', f10=None, f3=1 + i / 10) for i in range(30)]
    result = OvernightCandidateScanner.select(rows, datetime(2026, 9, 21, 14, 20), 18, allow_missing_ratio=True)
    assert len(result['candidates']) == 18
    assert sum(row['selectionLane'] == 'PRICE_STRENGTH' for row in result['candidates']) == 12
    assert sum(row['selectionLane'] == 'BROAD_RESEARCH' for row in result['candidates']) == 6
    assert result['candidates'][0]['instrumentCode'] == '600029.SH'
    assert all(row['volumeRatio'] is None for row in result['candidates'])


def test_successful_primary_scan_does_not_fetch_backup():
    now = datetime(2026, 9, 21, 14, 20)
    def unexpected(day):
        pytest.fail('successful primary must not invoke backup')
    scanner = OvernightCandidateScanner(fallback=SimpleNamespace(fetch=unexpected), clock=lambda: now)
    async def primary():
        return [quote()]
    scanner._quotes = primary
    assert scanner.scan(now, 6)['sourceCode'] == 'EASTMONEY_LIVE'


def test_recovery_keeps_missed_window_and_is_idempotent(flow):
    from finscope_market_data.overnight.recovery import recover_today
    auto, now, calls, scans = flow
    now[0] = now[0].replace(hour=15)
    auto.tick()
    original = auto.store.job('2026-09-21|TAIL|14:30')
    def generate(request, freeze_all, settle_cached, cohort):
        assert freeze_all and not settle_cached and cohort == 'CUSTOM'
        calls.append(request)
        return {'id': 'recovery', 'status': 'DATA_UNAVAILABLE',
                'evidenceKind': 'RETROSPECTIVE', 'warnings': ['missing minute data']}
    auto.service.generate = generate
    recovered = recover_today(auto, '14:30')
    assert recovered['status'] == 'PARTIAL'
    assert recovered['results'][0]['evidenceKind'] == 'RETROSPECTIVE'
    assert auto.store.job('2026-09-21|TAIL|14:30') == original
    assert recover_today(auto, '14:30') == recovered
    assert len(calls) == len(scans) == 1


def test_recovery_rejects_open_windows_and_retains_scan_failure(flow):
    from finscope_market_data.overnight.recovery import recover_today
    auto, now, calls, scans = flow
    with pytest.raises(ValueError, match='尚未结束'):
        recover_today(auto, '14:30')
    assert not auto.store.jobs()
    now[0] = now[0].replace(hour=15)
    def failed(at, limit):
        raise ValueError('no fresh quotes')
    auto.scanner.scan = failed
    assert recover_today(auto, '14:30')['status'] == 'FAILED'
    assert not calls


def test_candidate_filter_rejects_stale_halted_limit_up_and_unsupported_rows():
    now = datetime(2026, 9, 21, 14, 20)
    rows = [quote(), quote('600001', f3=9.8), quote('600002', f6=0), quote('600003', f14='ST测试'),
            quote('688001'), quote('600004', f124=1), quote('600005', f124=None),
            quote('600006', f124=quote()['f124'] + 5)]
    result = OvernightCandidateScanner.select(rows, now, 6)
    assert [r['instrumentCode'] for r in result['candidates']] == ['605058.SH']
    with pytest.raises(ValueError, match='时间戳'):
        OvernightCandidateScanner.select([quote(f124=1)], now, 6)


def test_scan_retains_losers_and_capacity_rejections_for_cohort_audits():
    result = OvernightCandidateScanner.select([quote(), quote('600001'), quote('600002', f3=-2)],
        datetime(2026, 9, 21, 14, 20), 1)
    observed = {row['instrumentCode']: row for row in result['observations']}
    assert len(observed) == 3
    assert sum(row['selected'] for row in observed.values()) == 1
    assert observed['600002.SH']['rejectionReasons'] == ['CHANGE_OUTSIDE_RULE']
    assert observed['605058.SH']['rejectionReasons'] == ['ACQUISITION_LIMIT']


def test_automation_routes_are_read_only_until_worker_runs(tmp_path):
    from finscope_market_data.app import create_app
    from finscope_market_data.settings import Settings
    client = TestClient(create_app(settings=Settings(data_dir=tmp_path)))
    initial = client.get('/v1/quant/overnight/automation').json()
    assert initial['enabled'] and initial['jobs'] == []
    assert not initial['ledgerFresh']
    light = client.get('/v1/quant/overnight/automation?performance=true').json()
    assert light['history'] == {'quantFactorComparison': initial['history']['quantFactorComparison']}
    assert light['joint'] == initial['joint']
    fast = client.get('/v1/quant/overnight/automation?performance=true&includePool=false').json()
    comparison = fast['history']['quantFactorComparison']
    assert comparison.pop('poolAuditDeferred') is True
    assert 'poolAudit' not in comparison
    assert comparison == {k: v for k, v in light['history']['quantFactorComparison'].items() if k != 'poolAudit'}
    assert client.get('/v1/quant/overnight/automation?includePool=false').json()['history'] == initial['history']
    assert 'history' not in client.get('/v1/quant/overnight/automation?summary=true&performance=true').json()
    response = client.post('/v1/quant/overnight/automation/context', json=context().model_dump(mode='json', by_alias=True))
    assert response.status_code == 200
    assert client.get('/v1/quant/overnight/automation').json()['positionCount'] == 1
    assert client.get('/v1/calendar/next-session?after=2026-09-30').json() == {'next_session': '2026-10-08'}
    assert client.get('/v1/calendar/next-session?after=2027-01-01').status_code == 503


def test_job_completion_requires_an_actual_forward_direction():
    from finscope_market_data.overnight.automation import prediction_summary
    missing = {'status': 'DATA_UNAVAILABLE', 'directionAvailable': False, 'evidenceKind': 'FORWARD'}
    valid = {'status': 'INSUFFICIENT_DATA', 'directionAvailable': True, 'evidenceKind': 'FORWARD'}
    assert prediction_summary([missing])['status'] == 'NO_PREDICTION'
    assert prediction_summary([missing, valid])['predictionCount'] == 1
    assert prediction_summary([missing, valid])['status'] == 'PARTIAL'
    assert prediction_summary([valid])['status'] == 'COMPLETED'
    assert prediction_summary([{**valid, 'evidenceKind': 'RETROSPECTIVE'}])['predictionCount'] == 0


def test_prewarm_is_once_per_minute_without_generating_a_prediction(flow):
    auto, now, calls, _ = flow
    warmed = []
    auto.service.prewarm = lambda codes: warmed.append(codes) or []
    auto.tick()
    auto.tick()
    assert len(warmed) == 1 and not calls
    now[0] += timedelta(minutes=1)
    auto.tick()
    assert len(warmed) == 2 and not calls
    assert all(job['phase'] != 'PREWARM' for job in auto.store.jobs())


def test_freezes_factor_comparison_with_the_job_even_if_pool_is_published_later(flow, tmp_path):
    import json

    auto, now, _, _ = flow
    auto.factor_directory = tmp_path
    auto.tick()
    now[0] = now[0].replace(minute=30, second=20)
    auto.tick()
    job = auto.store.job('2026-09-21|TAIL|14:30')
    assert job['quantFactors']['origin'] == 'FORWARD'
    assert job['quantFactors']['poolDay'] is None
    (tmp_path / '2026-09-18.json').write_text(json.dumps({
        'as_of_date': '2026-09-18', 'retrieved_at': '2026-09-18T16:00', 'candidates': []}))
    published = next(row for row in auto.status(summary=True)['jobs'] if row['key'] == job['key'])
    assert published['quantFactors'] == job['quantFactors']


def test_equal_budget_pool_expansion_runs_new_symbol_and_compares_target_specific_ranks(flow, tmp_path):
    from finscope_market_data.overnight.source_comparison import compose

    auto, now, calls, _ = flow
    auto.factor_directory = tmp_path
    baseline = [{'instrumentCode': f'60000{i}.SH', 'instrumentName': str(i)} for i in range(1, 5)]
    extra = {'instrumentCode': '600009.SH', 'instrumentName': '池外扫描遗漏股', 'quoteAt': '2026-09-21T14:20',
             'broadEligible': True}
    scan = {'candidates': baseline}
    scan['sourceCohorts'] = compose(scan, {'600009': {'poolDay': '2026-09-18'}}, [extra])
    auto.scanner.scan = lambda *_: scan
    def generate(req, **kwargs):
        calls.append((req.instrument_code, req.cost_bps, kwargs['cohort']))
        v = int(req.instrument_code[5]) / 100
        return {'id': req.instrument_code, 'status': 'WATCH', 'evidenceKind': 'FORWARD', 'warnings': [],
                'targets': [{'target': t, 'joint': {'status': 'AVAILABLE', 'expectedNetReturn': r}}
                            for t, r in [('OPEN', v), ('CLOSE', -v)]]}
    auto.service.generate = generate
    auto.tick()
    now[0] = now[0].replace(minute=30, second=20)
    auto.tick()
    job = next(j for j in auto.status(summary=True)['jobs'] if j['phase'] == 'PREDICT')
    study = job['sourceStudy']
    assert len(study['base']) == len(study['expanded']) == 4
    assert len(calls) == 5 and calls[-1] == ('600009.SH', calls[0][1], 'QUANT_POOL')
    assert study['targets']['OPEN']['expanded'][0]['code'] == '600009.SH'
    assert study['targets']['CLOSE']['expanded'][0]['code'] == '600001.SH'
    assert study['targets']['OPEN']['settled'] is None
    assert len(job['results']) == 4


def test_legacy_replay_never_fills_missing_prediction_or_outcome():
    from finscope_market_data.overnight.source_comparison import comparison
    cohorts = {'base': ['A'], 'expanded': ['B'], 'extra': [{'instrumentCode': 'B'}]}
    study = comparison(cohorts, [{'instrumentCode': 'A'}], [{'instrumentCode': 'A', 'evidenceKind': 'FORWARD',
        'projections': {'CLOSE': {'JOINT': -.012}}}], 'REPLAY', None)
    assert study['targets']['CLOSE']['base'][0]['expected'] == -.012
    assert not study['targets']['CLOSE']['expanded'] and study['targets']['CLOSE']['settled'] is None


def test_latest_quote_invalidates_old_hit_and_only_status_markers_exclude_names():
    now = datetime(2026, 9, 21, 14, 21)
    newer = quote()['f124'] + 45
    rows = [quote(f124=newer, f3=9.99), quote(), quote('600002', f14='华测C科技'),
            quote('600003', f14='*ST风险'), quote('600004', f14='N发行'),
            quote('600005', f14='C新股'), quote('600006', f14='正常N'),
            quote('600007', f124=newer - 166), quote('600008', f14=None)]
    result = OvernightCandidateScanner.select(rows, now, 6)
    assert {r['instrumentCode'] for r in result['candidates']} == {'600002.SH', '600006.SH'}
    assert next(r for r in result['observations'] if r['instrumentCode'] == '605058.SH')['changePct'] == 9.99


def test_refresh_keeps_original_cohort_but_skips_limit_and_missing_quotes(flow):
    auto, now, calls, _ = flow
    rows = [quote(f'60000{i}') for i in range(1, 4)]
    auto.scanner.scan = lambda at, limit: OvernightCandidateScanner.select(rows, at, limit)
    def batch(symbols, day):
        assert len(symbols) == 3
        if now[0].minute == 29:
            raise OSError('offline')
        return [{'code': f'sh60000{i}', 'name': '测试', 'trade': 23, 'change_pct': change,
                 'amount': 2e8, 'high': 23.2, 'low': 20, 'open': 21,
                 'observed_at': now[0].replace(tzinfo=ZoneInfo('Asia/Shanghai'))}
                for i, change in [(1, 2), (2, 9.9)]]
    scanner = OvernightCandidateScanner(fallback=SimpleNamespace(fetch_batch=batch, source_code='TENCENT_BATCH_A_SPOT'), clock=auto.clock)
    auto.scanner.recheck = scanner.recheck
    for minute in (20, 28, 28, 29, 30, 30):
        now[0] = now[0].replace(minute=minute)
        auto.tick()
    assert not calls
    now[0] = now[0].replace(second=20)
    auto.tick()
    job = auto.store.job('2026-09-21|TAIL|14:30')
    assert [req.instrument_code for req in calls] == ['600001.SH']
    assert len(job['results']) == len(job['candidates']) == 3
    assert set(job['quoteCheck']['excluded']) == {'600002.SH', '600003.SH'}
    assert job['quoteCheck']['status'] == 'FAILED'
    verified = job['quoteCheck']['verified']['600001.SH']
    assert verified['price'] == 23 and verified['amount'] == 2e8
    assert verified['source'] == 'TENCENT_BATCH_A_SPOT' and verified['receivedAt'] == verified['quoteAt']


def test_stale_ledger_records_miss_even_when_scheduler_keeps_running(flow):
    auto, now, calls, _ = flow
    for hour in (15, 16, 17, 18):
        now[0] = now[0].replace(hour=hour)
        auto.tick()
    assert auto.store.job('2026-09-21|HOLDING|MISSED')['status'] == 'MISSED'
    assert not calls


def test_empty_fresh_ledger_is_not_a_missed_window(flow):
    auto, now, _, _ = flow
    now[0] = now[0].replace(hour=16)
    auto.sync_context(AutomationContext())
    auto.tick()
    now[0] = now[0].replace(hour=18)
    auto.tick()
    assert not auto.store.job('2026-09-21|HOLDING|MISSED')
