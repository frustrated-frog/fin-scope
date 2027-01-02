from datetime import date, datetime

import pytest

from finscope_market_data.overnight.action_verification import ActionVerificationStore
from finscope_market_data.overnight.store import OvernightStore
from finscope_market_data.providers.baostock_actions import BaostockActionProvider, FIELDS


def test_company_action_contract_checks_identity_dates_and_factors():
    args = ('600000.SH', date(2026, 1, 1), date(2026, 9, 30))
    row = ['sh.600000', '2026-06-15', '1', '2', '1.01']
    result = BaostockActionProvider.parse({'fields': list(FIELDS), 'rows': [row]}, *args)
    assert result['exDates'] == ['2026-06-15']
    empty = BaostockActionProvider.parse({'fields': list(FIELDS), 'rows': []}, *args)
    assert empty['status'] == 'COVERED' and empty['exDates'] == []
    for column, value in ((0, 'sh.600001'), (1, '2026-10-09'), (2, 'nan'), (3, '-1')):
        changed = row.copy()
        changed[column] = value
        with pytest.raises(ValueError):
            BaostockActionProvider.parse({'fields': list(FIELDS), 'rows': [changed]}, *args)


def test_action_audit_preserves_labels_and_all_evaluation_rows(tmp_path):
    store = ActionVerificationStore(OvernightStore(tmp_path / 'actions.db'))
    row = {'instrumentCode': '600000.SH', 'signalDate': '2026-06-12', 'exitAt': '2026-06-15T15:00:00', 'actualReturn': -.05}
    now = datetime(2026, 9, 30, 19)
    unknown, audit = store.annotate([row], now)
    assert not unknown[0]['actionsVerified'] and unknown[0]['trainingEligible']
    store.save({'instrumentCode': '600000.SH', 'fromDate': '2026-01-01', 'throughDate': '2026-09-29',
                'exDates': ['2026-06-15'], 'status': 'COVERED'}, now)
    verified, audit = store.annotate([row], now)
    assert len(verified) == 1 and verified[0]['actualReturn'] == -.05
    assert audit['verifiedRows'] == audit['affectedRows'] == 1
    assert not verified[0]['trainingEligible']
    assert not store.annotate([row], datetime(2026, 9, 30, 18))[0][0]['actionsVerified']


def test_automatic_action_audit_includes_frozen_candidates_outside_public_pool(tmp_path):
    from types import SimpleNamespace
    from finscope_market_data.overnight.automation_store import AutomationStore
    from finscope_market_data.overnight.action_verification import OvernightActionVerification
    from finscope_market_data.overnight.universe import POOL_KEY
    store = OvernightStore(tmp_path / 'outside.db')
    meta = AutomationStore(store)
    now = datetime(2026, 11, 14)
    meta.put(POOL_KEY, {'members': [{'instrumentCode': '600000.SH'}]})
    job = meta.claim('2026-11-13|SCAN|14:30', datetime(2026, 11, 13, 14, 20),
                     {'phase': 'DISCOVER', 'signalDate': '2026-11-13', 'cutoff': '14:30'})
    meta.finish(job, now, status='COMPLETED', snapshotAt='2026-11-13T14:20:00',
                candidates=[{'instrumentCode': '605058.SH'}])
    calls = []
    def fetch(code, start, end):
        calls.append(code)
        return {'instrumentCode': code, 'fromDate': str(start), 'throughDate': str(end), 'exDates': []}
    automation = SimpleNamespace(clock=lambda: now, store=meta, service=SimpleNamespace(store=store))
    worker = OvernightActionVerification(automation, SimpleNamespace(fetch=fetch))
    worker.tick()
    worker.tick()
    assert calls == ['605058.SH', '600000.SH']


def test_verified_distribution_is_gross_cash_on_exact_ex_day_only(tmp_path):
    from finscope_market_data.paper.cross_execution import ArchivedTape
    from finscope_market_data.providers.baostock_actions import cash_distribution

    code = "600000.SH"
    ex = "2026-09-30"
    record = dict(code="sh.600000", dividRegistDate="2026-09-29", dividOperateDate=ex, dividPayDate=ex,
                  dividCashPsBeforeTax="0.07", dividStocksPs="0.0", dividReserveToStockPs="",
                  dividCashStock="10派0.7元（含税，扣税后0.63或0.7元）")
    for change in (dict(code="sh.600001"), dict(dividPayDate=""), dict(dividOperateDate="2026-09-28"),
                   dict(dividCashPsBeforeTax="0.063"), dict(dividCashStock="10派0.7元转增2股"),
                   dict(dividStocksPs=".2"), dict(dividReserveToStockPs=".3")):
        assert cash_distribution(record | change, code, {ex}) is None
    result = BaostockActionProvider.parse(dict(fields=list(FIELDS), rows=[["sh.600000", ex, "1", "1", "1"]],
                                               dividends=[record]), code, date(2026, 9, 1), date(2026, 9, 30))
    store = ActionVerificationStore(OvernightStore(tmp_path / "overnight-research.db"))
    store.save(result, datetime(2026, 10, 1, 10))
    tape = ArchivedTape(tmp_path, "2026-09-01", "2026-10-02")
    tape.warm({"600000": [ex]})
    assert tape.actions("600000", ex)[0]["dividend_per_share"] == .07
    assert tape.actions("600000", ex)[0]["pay_date"] == ex
    assert tape.actions("600000", "2026-09-29") == []
    assert tape.actions("600000", "2026-10-01") is None


def test_per_ten_gross_cash_preserves_seventh_digit_only_with_matching_six_place_quote():
    from finscope_market_data.providers.baostock_actions import cash_distribution

    code, ex = "000858.SZ", "2026-07-16"
    row = dict(code="sz.000858", dividRegistDate="2026-07-15", dividOperateDate=ex, dividPayDate=ex,
               dividCashPsBeforeTax="2.579685", dividStocksPs="0.000000", dividReserveToStockPs="",
               dividCashStock="10派25.796852元（含税，扣税后23.217167或25.796852元）")
    assert cash_distribution(row, code, {ex})["dividend_per_share"] == 2.5796852
    for change in (dict(dividCashPsBeforeTax="2.579686"), dict(dividCashPsBeforeTax="2.5796850"),
                   dict(dividCashStock="10派25.796852元（税后）"), dict(dividCashStock="10派25.796852元（不含税）"),
                   dict(dividCashStock="10派25.796852元"), dict(dividStocksPs=".1")):
        assert cash_distribution(row | change, code, {ex}) is None
