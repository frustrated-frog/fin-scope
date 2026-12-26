from copy import deepcopy
from datetime import datetime
from statistics import fmean

import pytest

from finscope_market_data.overnight import morning_pool as pool, v2_ranking, v2_evaluation
from finscope_market_data.overnight.return_distribution import digest
from test_overnight_automation import flow

DAY = '2026-09-10'
PROBS = [.61, .52, .42, .38, .40, .37]


def sample(cut='14:30', *, day=DAY, cost=20, values=PROBS):
    rows = [{'code': str(i), 'reportId': f'{day}-{cut}-{i}', 'probability': p} for i, p in enumerate(values)]
    morning = {'asOf': f'{day}T{cut}:00', 'target': '10:00', 'profile': f'TAIL_ENTRY|{cut}|{cost}', 'rows': rows}
    morning['fingerprint'] = digest(morning)
    study = {'origin': 'FORWARD', 'morningMove': morning, 'morningPool': pool.freeze(morning)}
    window = {'day': day, 'costBps': cost, 'morningId': morning['fingerprint'],
              'calibration': [{'code': r['code'], 'reportId': r['reportId'], 'morning': r,
                               'actual': .01 if r['code'] == '0' else 0., 'actualOpen': 0.} for r in rows]}
    return {'day': day, 'cutoff': cut, 'study': study, 'selectionReview': window}


def test_pool_uses_all_and_only_issued_predictions_without_altering_their_rank():
    before = deepcopy(PROBS)
    trial = pool.probabilities(PROBS)
    assert PROBS == before
    assert fmean(trial) == pytest.approx(fmean(PROBS))
    assert trial == pytest.approx([(p + .9) / 3 for p in PROBS])
    assert trial[0] > .5 > trial[1]
    assert pool.probabilities(PROBS[::-1]) == trial[::-1]
    assert pool.probabilities(PROBS[:5]) == PROBS[:5]
    assert pool.probabilities([.5] * 18) == [.5] * 18
    for bad in ([], [False], [float('nan')], [float('inf')], [-.01], [1.01]):
        with pytest.raises(ValueError):
            pool.probabilities(bad)


def test_pool_rederives_the_trial_and_rejects_a_changed_binding_even_after_rehashing():
    entry = sample()
    original = entry['study']
    assert pool.matches(original)
    assert not pool.matches({**original, 'origin': 'REPLAY'})
    for field, value in [('code', 'X'), ('reportId', 'other'), ('probability', .5)]:
        study = deepcopy(original)
        trial = study['morningPool']
        trial['rows'][0][field] = value
        trial['fingerprint'] = digest({k: v for k, v in trial.items() if k != 'fingerprint'})
        assert not pool.matches(study)
    for field in ('morningId', 'asOf', 'target', 'version', 'fingerprint'):
        assert not pool.matches({**original, 'morningPool': {**original['morningPool'], field: 'X'}})
    assert not pool.matches({**original, 'morningMove': sample('14:45')['study']['morningMove']})
    morning = deepcopy(original['morningMove'])
    morning['rows'][0]['reportId'] = morning['rows'][1]['reportId']
    with pytest.raises(ValueError):
        pool.freeze(morning)


def test_latest_prediction_precedes_settlement_and_never_replaces_missing_or_unchecked_pairs():
    early, late = sample(), sample('14:45')
    rows = late['selectionReview']['calibration']
    rows[1]['actualOpen'] = None
    late['selectionReview']['uncheckedActions'] = ['2']
    early['selectionReview']['calibration'][0]['actual'] = -.01
    out, = pool.review([late, early])
    other = out['cutoffs']['14:30']
    assert other['forecasts'] == other['samples'] == 6 and other['up'] == 0
    assert other['fixed'] == 1 and other['base']['falseCalls'] == 2 and other['trial']['falseCalls'] == 1
    assert out['forecasts'] == 6 and out['samples'] == 4 and out['missing'] == out['unchecked'] == 1
    assert out['up'] == 1 and out['trial']['correct'] == out['base']['correct'] == 4
    assert out['unscoredChanges'] == 1 and out['fixed'] == out['broken'] == 0
    assert out['history'][0]['changes'][0]['status'] == 'MISSING'
    rows[1]['actualOpen'] = -.01
    active, = pool.review([early, late])
    assert active['trial']['hits'] == 1 and active['base']['hits'] == 2 and active['broken'] == 1
    assert out['history'][0]['changes'][0]['trial'] == active['history'][0]['changes'][0]['trial']


def test_missing_original_reference_does_not_shrink_the_issued_pool_or_reopen_earlier_slots():
    early, late = sample(), sample('14:45')
    late['selectionReview']['calibration'] = late['selectionReview']['calibration'][2:]
    merged, = pool.review([late, early])
    assert merged['forecasts'] == 6 and merged['outsideOriginal'] == 2 and merged['samples'] == 4
    assert merged['up'] == 0 and merged['unscoredChanges'] == 1
    change, = merged['history'][0]['changes']
    assert change['cutoff'] == '14:45' and change['status'] == 'OUTSIDE_ORIGINAL'
    assert change['trial'] == pool.probabilities(PROBS)[1]


def test_legacy_and_corrupt_trials_never_get_reconstructed_or_merged_across_costs():
    early, late = sample(), sample('14:45')
    assert not pool.review([])
    late['study'].pop('morningPool')
    assert not pool.review([late])
    out, = pool.review([early, late])
    assert out['errors'] == 0 and out['forecasts'] == 0
    assert out['selectionEffect'] is None
    assert out['fixedQuota']['days'] == 0 and out['fixedQuota']['incomplete'] == 1
    assert out['cutoffs']['14:30']['samples'] == 6
    late['study']['morningPool'] = early['study']['morningPool']
    first, second = pool.review([sample(cost=30), early, late])
    assert first['costBps'] == 20 and first['errors'] == 1 and first['forecasts'] == 0
    assert second['costBps'] == 30 and second['forecasts'] == 6
    assert 'brier' not in first['trial']
    early['study']['origin'] = 'REPLAY'
    assert not pool.review([early])


def test_daily_weighting_and_zero_increment_ties_are_consistent_with_morning_review():
    first = sample()
    second = sample(day='2026-09-11', values=[.5] * 6)
    for row in second['selectionReview']['calibration'][1:]:
        row['actual'] = None
    out, = pool.review([first, second])
    assert out['samples'] == 7 and out['base']['correct'] == 5 and out['trial']['correct'] == 6
    assert out['trial']['dailyAccuracy'] == .5 and out['gainWithoutBest'] == 0
    base = fmean((p - int(i == 0)) ** 2 for i, p in enumerate(PROBS))
    assert out['base']['brier'] == pytest.approx((base + .25) / 2)
    assert out['trial']['called'] == out['trial']['hits'] == 1


def test_quota_reserves_every_issued_slot_before_matching_any_leg():
    rows = {
        (DAY, 'a'): dict(code='a', base=.60, trial=.38, status='PAIRED', up=False),
        (DAY, 'b'): dict(code='b', base=.75, trial=.37, status='MISSING'),
        (DAY, 'c'): dict(code='c', base=.50, trial=.48, status='PAIRED', up=True),
        (DAY, 'd'): dict(code='d', base=.40, trial=.56, status='UNCHECKED'),
        (DAY, 'e'): dict(code='e', base=.40, trial=.33, status='PAIRED', up=False),
    }
    before = deepcopy(rows)
    result = pool.comparison(rows)
    assert rows == before
    effect = result['selectionEffect']
    assert effect['gain'] == 1 and effect['samples'] == 3
    assert effect['callCountEffect'] == pytest.approx(1 / 3)
    assert effect['stockEffect'] == pytest.approx(2 / 3)
    assert 'gainBlockInterval95' not in effect
    quota = result['fixedQuota']
    assert quota['slots'] == quota['replaced'] == 2
    assert quota['confirmedGain'] == quota['addedMissing'] == quota['removedMissing'] == 1
    assert (quota['minGain'], quota['maxGain']) == (0, 2)
    assert result['trial']['called'] == 0
    rows[DAY, 'b'].update(status='PAIRED', up=True)
    rows[DAY, 'd'].update(status='PAIRED', up=False)
    resolved = pool.comparison(rows)['fixedQuota']
    assert resolved['slots'] == resolved['replaced'] == 2
    assert resolved['confirmedGain'] == resolved['minGain'] == resolved['maxGain'] == 0


def test_quota_does_not_rank_an_incomplete_day_or_break_a_tie_by_code():
    rows = {
        (DAY, 'a'): dict(code='a', base=.60, trial=.4, status='PAIRED', up=False),
        (DAY, 'b'): dict(code='b', base=.50, trial=.4, status='PAIRED', up=True),
        ('2026-09-11', 'c'): dict(code='c', base=.60, trial=.6, status='PAIRED', up=True),
        ('2026-09-11', 'd'): None,
    }
    result = pool.comparison(rows)
    assert result['selectionEffect']['days'] == 2 and result['selectionEffect']['samples'] == 3
    quota = result['fixedQuota']
    assert quota['tied'] == quota['incomplete'] == 1
    assert quota['days'] == quota['slots'] == 0


def test_forward_job_stores_comparison_before_deadline_and_preserves_base_on_failure(flow, monkeypatch):
    auto, _, _, _ = flow
    study = sample()['study']
    morning = study['morningMove']
    now = datetime.fromisoformat(morning['asOf'])
    original = {'version': v2_ranking.VERSION, 'costBps': 20}
    monkeypatch.setattr(v2_ranking, 'observations', lambda *args: [{'code': '0'}])
    monkeypatch.setattr(v2_ranking.staged_forecast, 'enrich', lambda *args: None)
    monkeypatch.setattr(v2_ranking.scan_path, 'enrich', lambda *args: None)
    monkeypatch.setattr(v2_ranking, 'study', lambda *args: dict(original))

    def predict(*args, experiments):
        experiments['morningMove'] = morning

    monkeypatch.setattr(v2_ranking.continuation_evidence, 'predict', predict)
    result = v2_ranking.forward_study(auto.service.store, now, [], [], 20)
    assert result['morningPool'] == study['morningPool']
    assert result['morningPriceVersion'] == v2_ranking.morning_price_marks.VERSION
    result.update(origin='FORWARD', computedAt='2026-09-10T14:35:00')
    job = auto.store.claim(f'{DAY}|TAIL|14:30', now, {'phase': 'PREDICT', 'signalDate': DAY,
                                                      'cutoff': '14:30', 'mode': 'TAIL_ENTRY'})
    auto.store.finish(job, now.replace(minute=35), status='COMPLETED', shadowStudy=result)
    with auto.service.store.connect() as db:
        saved = v2_evaluation.frozen(db, now.replace(hour=17))[DAY, '14:30']
        assert 'morningMove' not in saved and 'morningPool' not in saved
        assert 'morningPriceVersion' not in saved

    def fail(*args):
        raise ValueError('No trial')

    monkeypatch.setattr(pool, 'freeze', fail)
    failed = v2_ranking.forward_study(auto.service.store, now, [], [], 20)
    assert failed['morningMove'] == morning and 'morningPool' not in failed
    assert failed['morningPoolError'] == 'ValueError'
