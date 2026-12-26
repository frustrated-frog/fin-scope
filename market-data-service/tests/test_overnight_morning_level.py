from copy import deepcopy
import gzip
import json
import sqlite3

import numpy as np
import pytest

from finscope_market_data.overnight import continuation, continuation_evidence as evidence
from finscope_market_data.overnight import morning_level as level, morning_level_replay as replay
from finscope_market_data.overnight import morning_move, morning_pair, morning_pool
from test_overnight_morning_move import THROUGH, panel
from test_overnight_morning_pair import cli
from test_overnight_morning_pool import sample


def test_only_the_level_changes_and_zero_slope_does_not_require_division():
    raw = [.8, .7, .6, .5, .4, .3]
    issued = [.5 + .4 * (p - .5) for p in raw]
    assert level.probabilities(raw, issued, .4, .4) == morning_pool.probabilities(issued)
    calibrated = level.probabilities(raw, issued, .4, .6)
    assert calibrated == pytest.approx([p + .005 for p in morning_pool.probabilities(issued)])
    assert level.probabilities(raw, [.5] * 6, 0., .6) == pytest.approx([.515] * 6)
    assert level.probabilities(raw, [.5] * 6, 0., 0.) == [.5] * 6
    assert level.probabilities(raw[:5], issued[:5], .4, .6) == issued[:5]


@pytest.mark.parametrize('raw,original,slope,coefficient', [
    ([], [], 0., 0.), ([1.], [], 0., .5), ([True], [.5], 0., 0.),
    ([float('nan')], [.5], 0., .4), ([0.], [.5], float('inf'), .5),
    ([0.], [.5], 0., 1.01), ([1.], [.5], .1, .5), ([.5], [.5000000000001], .1, .5)])
def test_level_rejects_invalid_inputs_and_any_change_to_the_parent_direction(raw, original, slope, coefficient):
    with pytest.raises(ValueError):
        level.probabilities(raw, original, slope, coefficient)


def test_recalibration_counts_each_complete_day_once_and_purges_unsettled_outcomes():
    data = morning_move.samples(panel(), THROUGH)
    days, exits, x, y = data
    before = sorted(set(exits))[-10]
    model = morning_move.fit(data, before)
    # Add unbalanced coverage and a day below the peer minimum.
    take = (days != model['audit']['calibrationStart']) | (np.arange(len(days)) % 2 == 0)
    thinned = tuple(a[take] for a in data)
    with pytest.raises(ValueError, match='calibration dates'):
        level.fit(model, thinned, before)
    extra = (days == model['audit']['calibrationStart']) & (np.arange(len(days)) % 2 == 0)
    uneven = tuple(np.concatenate((a, a[extra])) for a in data)
    days, exits, x, y = uneven
    reference = []
    for day in sorted(set(days[exits < before]))[-continuation.CALIBRATION_DAYS:]:
        selected = (days == day) & (exits < before)
        pred = model['direction'].predict_proba(continuation.scale(x[selected], model))[:, 1]
        reference.append((np.mean(pred) - .5, np.mean(y[selected] > 0) - .5))
    delta, target = np.asarray(reference).T
    expected = np.clip(np.mean(delta * target) / (np.mean(delta ** 2) + morning_move.PRIOR_SPREAD ** 2), 0., 1.)
    assert level.fit(model, uneven, before) == pytest.approx(expected)
    y[exits >= before] = np.nan
    x[exits >= before] = 100.
    assert level.fit(model, uneven, before) == pytest.approx(expected)
    y[extra.nonzero()[0][0]] = np.nan
    with pytest.raises(ValueError, match='outcomes'):
        level.fit(model, uneven, before)


def test_pairing_stays_separate_by_cost_and_uses_the_last_neutral_and_settlement_flags():
    early = sample(values=[.5] * 6)
    late = sample('14:45', values=[.5] * 6)
    other = sample('14:45', cost=30, values=[.5] * 6)
    rows = [late, early, other]
    late['selectionReview']['calibration'][0]['actual'] = None
    levels = {}
    for entry, value, slope in [(early, .7, .2), (late, .4, 0.), (other, .4, .1)]:
        m = entry['study']['morningMove']
        issued = {(r['code'], r['reportId']): value for r in m['rows']}
        levels[m['fingerprint']] = issued, {'slope': slope}
    original = deepcopy(rows)
    result = morning_pair.replay(rows, levels=levels)
    assert original == rows and not result['eligible'] and not result['prospective']
    first, second = result['groups']
    assert first['level']['neutral']['forecasts'] == 6
    assert first['level']['overall']['trial']['called'] == 5
    assert first['level']['vsPaired']['unscoredChanges'] == 1
    assert second['level']['overall']['trial']['called'] == second['level']['neutral']['forecasts'] == 0
    assert '分开校准' in cli.markdown({**result, 'through': THROUGH, 'parentSource': 'REPLAY'})
    levels[early['selectionReview']['morningId']][0].popitem()
    with pytest.raises(ValueError, match='Incomplete'):
        morning_pair.replay(rows, levels=levels)


def test_replay_refits_the_exact_archive_and_rejects_a_missing_vector_or_purged_blob(monkeypatch):
    original = panel()
    day = '2026-12-14'
    archive = dict(createdAt='2026-12-13T10:00:00', labelsThrough=THROUGH,
                   artifactId='w1', profile='TAIL_ENTRY|14:30|20')
    entry = sample(day=day)
    cal = {'asOf': f'{day}T14:30:00', 'fingerprint': 'cal',
           'rows': entry['study']['morningMove']['rows']}
    vectors = {r['reportId']: original['directionRows'][i]['features'] for i, r in enumerate(cal['rows'])}
    value = morning_move.predict(morning_move.train(original, THROUGH), archive, cal, vectors)
    entry['study'] = dict(tailCalibration=cal, morningMove=value,
                          continuation={**archive, 'version': continuation.VERSION})
    entry['selectionReview']['morningId'] = value['fingerprint']
    monkeypatch.setattr(evidence, 'vector', lambda db, decision, row, cost: vectors.get(row['reportId']))
    with sqlite3.connect(':memory:') as db:
        db.execute('CREATE TABLE overnight_joint_artifact(id, profile_key, created_at, labels_through, panel, payload)')
        raw = gzip.compress(json.dumps(original).encode())
        db.execute('INSERT INTO overnight_joint_artifact VALUES (?,?,?,?,?,?)',
                   ('w1', archive['profile'], archive['createdAt'], THROUGH, raw,
                    json.dumps({'closeDirection': {'features': evidence.FEATURES}})))
        inputs = replay.estimate(db, [entry])
        forecasts, audit = inputs[value['fingerprint']]
        assert len(forecasts) == audit['count'] == 6 and 0 <= audit['levelSlope'] <= 1
        assert audit['slope'] == value['slope']
        with pytest.raises(ValueError, match='Conflicting'):
            replay.estimate(db, [entry, entry])
        changed = deepcopy(entry)
        changed['selectionReview']['costBps'] = 30
        with pytest.raises(ValueError, match='Unverified'):
            replay.estimate(db, [changed])
        changed = deepcopy(entry)
        changed['study']['morningMove']['rows'][0]['probability'] = .7
        with pytest.raises(ValueError, match='Unverified'):
            replay.estimate(db, [changed])
        vectors.popitem()
        with pytest.raises(ValueError, match='features'):
            replay.estimate(db, [entry])
        db.execute("UPDATE overnight_joint_artifact SET panel=x'0000'")
        with pytest.raises(ValueError, match='training archive'):
            replay.estimate(db, [entry])
