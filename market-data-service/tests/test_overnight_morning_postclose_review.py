from datetime import datetime, timedelta
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from finscope_market_data.overnight import morning_postclose_review as review, morning_price_marks
from finscope_market_data.overnight.action_verification import ActionVerificationStore
from finscope_market_data.overnight.automation import OvernightAutomation
from finscope_market_data.overnight.capture import OvernightCapture
from finscope_market_data.overnight.service import OvernightService
from finscope_market_data.providers.baostock_actions import BaostockActionProvider
from test_overnight_automation import flow
from test_overnight_morning_postclose import NOW, SIGNAL, publish, registration, set_time
from test_overnight_morning_price_marks import DUE, LATER, TARGET_DAY, tape

spec = importlib.util.spec_from_file_location(
    'review_morning_postclose', Path(__file__).parents[1] / 'scripts/review_morning_postclose.py')
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)
CLOSE = DUE.replace(hour=11, minute=30, second=0)


def result(auto, at):
    with auto.service.store.connect() as db:
        return review.review(db, auto.service.store.path, SIGNAL, at)


def test_no_score_until_first_mark_and_never_fill_gaps_from_another_comparison_or_cache(flow):
    auto, now, calls, _ = flow
    publish(auto)
    assert not auto.opening.pending_exits(DUE)
    value, _ = registration(auto)
    original = [r['code'] for r in value['rows']]
    assert len(auto.opening.pending_exits(DUE)) == len(original)
    auto.service.store.save_bars(original[0], tape())
    now[0] = DUE
    auto.opening.freeze_marks(DUE, {original[1]: tape(10.), original[3]: tape(9.98)})
    assert not auto.store.get(morning_price_marks.key(TARGET_DAY, original[1]))
    auto.store.put(morning_price_marks.key(TARGET_DAY, original[0]),
                   auto.store.get(review.key(TARGET_DAY, original[1])))
    before = result(auto, DUE)
    assert before['counts'] == {'NOT_DUE': 10} and before['scores'] is None
    assert not before['eligible'] and before['origin'] == 'POST_CLOSE'
    ready = result(auto, LATER)
    assert ready['state'] == 'COLLECTING' and ready['counts'] == {'COLLECTING': 8, 'PRICED': 2}
    assert not ready['rows'][1]['up'] and ready['rows'][1]['onePrice']
    assert ready['scores']['base']['correct'] == 0 and ready['scores']['pooled']['correct'] == 1
    assert ready['scores']['pooled']['corrected'] == 1 and ready['scores']['pooled']['worst'] == 1
    assert ready['verifiedScores'] is None and 'brier' not in ready['scores']['ranked']
    assert not auto.opening.pending_exits(CLOSE)
    assert len(auto.opening.pending_exits(LATER)) == 8
    now[0] = LATER
    auto.opening.freeze_marks(LATER, {original[1]: tape(11.), original[3]: tape(11.)})
    closed = result(auto, CLOSE)
    assert closed['state'] == 'CLOSED' and closed['counts'] == {'NO_MARK': 8, 'PRICED': 2}
    assert closed['scores'] == ready['scores'] and not calls
    assert json.loads(json.dumps(closed, allow_nan=False)) == closed


def test_normal_window_and_post_close_registration_reuse_one_refresh_and_keep_distinct_receipts(flow, monkeypatch):
    auto, now, calls, _ = flow
    publish(auto, probs=[.54])
    value, _ = registration(auto)
    row, = value['rows']
    code = row['code']
    pool = {'14:45': dict(rows=[row], fingerprint='original-issued-pool')}
    monkeypatch.setattr('finscope_market_data.overnight.morning_pool.price_cohorts', lambda *args: pool)

    def fetch(symbol, at):
        calls.append((symbol, at))
        return tape()

    service = OvernightService(auto.service.store, SimpleNamespace(fetch=fetch), auto.service.clock)
    now[0] = DUE
    assert len(auto.opening.pending_exits(now[0])) == 1
    OvernightCapture(service, auto.opening).tick()
    assert calls == [(code, DUE)]
    regular = auto.store.get(morning_price_marks.key(TARGET_DAY, code))
    registered = auto.store.get(review.key(TARGET_DAY, code))
    assert regular['parents'] == {'14:45': 'original-issued-pool'}
    assert registered['parents'] == {'14:45': value['fingerprint']}
    assert regular['first'] == registered['first'] and regular['last'] == registered['last']
    assert not OvernightAutomation(service, auto.scanner).opening.pending_exits(LATER)
    auto.store.put(review.key(TARGET_DAY, code), regular)
    assert result(auto, LATER)['counts'] == {'INVALID_MARK': 1}


def test_missing_changes_and_ex_dates_are_never_removed_from_the_full_comparison(flow):
    auto, now, *_ = flow
    publish(auto)
    registration(auto)
    actions = ActionVerificationStore(auto.service.store)
    now[0] = DUE
    auto.opening.freeze_marks(DUE, {'600000.SH': tape(), '600001.SH': tape(9.99), '600003.SH': tape()})
    when = datetime(2026, 9, 12, 12)
    for code in ('600000.SH', '600003.SH'):
        actions.save(dict(instrumentCode=code, source=BaostockActionProvider.source, status='COVERED',
                          fromDate=str(SIGNAL), throughDate=TARGET_DAY,
                          exDates=[TARGET_DAY] if code == '600003.SH' else []), when)
    early = result(auto, when)
    assert early['scores']['pooled']['worsened'] == 1 and early['verifiedScores'] is None
    after = result(auto, when + timedelta(seconds=1))
    assert after['forecasts'] == 10 and after['counts'] == {'PRICED': 2, 'NO_MARK': 7, 'EX_DATE': 1}
    assert after['scores']['pooled']['unknown'] == 1 and after['scores']['pooled']['worst'] == -1
    assert after['verifiedScores']['base']['samples'] == 1 and after['verifiedScores']['pooled']['worst'] == -1


def test_damaged_registration_never_blocks_existing_opening_targets(flow, monkeypatch):
    auto, now, *_ = flow
    publish(auto, probs=[.54])
    value, path = registration(auto)
    row, = value['rows']
    path.write_text('{')
    set_time(path, NOW)
    pool = {'14:45': dict(rows=[row], fingerprint='original-issued-pool')}
    monkeypatch.setattr('finscope_market_data.overnight.morning_pool.price_cohorts', lambda *args: pool)
    assert len(auto.opening.pending_exits(DUE)) == 1
    now[0] = DUE
    auto.opening.freeze_marks(DUE, {row['code']: tape()})
    assert auto.store.get(morning_price_marks.key(TARGET_DAY, row['code']))
    assert not auto.store.get(review.key(TARGET_DAY, row['code']))
    with pytest.raises(ValueError):
        result(auto, CLOSE)


def test_read_only_report_never_implies_a_hit_before_settlement(flow, monkeypatch):
    auto, now, *_ = flow
    publish(auto)
    value, _ = registration(auto)
    database = auto.service.store.path

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now[0].replace(tzinfo=tz)

    monkeypatch.setattr(cli, 'datetime', Clock)
    now[0] = DUE
    text = cli.markdown(cli.evaluate(database, SIGNAL))
    assert '尚未到期' in text and '14:30 档无原预测' in text
    assert '判对 / 有价' not in text and text.count('| 6000') == 10
    assert text.index('600003.SH') < text.index('600000.SH')
    assert value['fingerprint'] in text
    auto.opening.freeze_marks(DUE, {'600003.SH': tape(10.), '600002.SH': tape(10.15)})
    now[0] = CLOSE
    settled = cli.markdown(cli.evaluate(database, SIGNAL))
    assert '原模型 | 1 / 2 | 50.00%' in settled and '同档收缩 | 2 / 2 | 100.00%' in settled
    assert '缺同批行情 8 只' in settled and '10 → 10 元 · 平 · 新浪' in settled
    assert '除权待核' in settled and '含一字线' in settled and '尚无可计分的同批实价' in settled
    assert '略高于 50%' in cli._call({'base': .50000001}, 'base')
    assert '略低于 50%' in cli._call({'base': .49999999}, 'base')
    assert cli._call({'base': .5}, 'base').startswith('未涨')
