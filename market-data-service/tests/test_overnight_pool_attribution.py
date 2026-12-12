from datetime import datetime
import json
import sqlite3

import pytest

from finscope_market_data.overnight import pool_attribution as attribution
from finscope_market_data.overnight.direction_dataset import TARGET
from finscope_market_data.overnight.pool_audit import counts


def window():
    codes = list('abcd')
    return {'trial': {'base': codes}, 'snapshotAt': '2026-12-10T14:20:10', 'cutoff': '14:30', 'day': '2026-12-10',
            'rows': [{'code': code, 'selected': code in codes, 'qualified': code != 'f', 'return': value}
                     for code, value in zip('abcdef', (.06, -.03, 0, .04, .10, -.04))]}


def prediction(w):
    return {'key': '2026-12-10|TAIL|14:30', 'mode': 'TAIL_ENTRY', 'phase': 'PREDICT',
            'signalDate': w['day'], 'cutoff': w['cutoff'], 'snapshotAt': w['snapshotAt'],
            'status': 'COMPLETED', 'finishedAt': '2026-12-10T14:33:00',
            'candidates': [{'instrumentCode': code} for code in w['trial']['base']],
            'results': [{'instrumentCode': code, 'reportId': code, 'evidenceKind': 'FORWARD',
                         'direction': {'upProbability': prob, 'target': TARGET, 'selectedModel': 'TREE'}}
                        for code, prob in zip('abcd', (.55, .55, .4, .3))]}


def attach(w, job):
    with sqlite3.connect(':memory:') as db:
        db.execute('CREATE TABLE overnight_automation_job(key TEXT PRIMARY KEY,payload TEXT)')
        db.execute('INSERT INTO overnight_automation_job VALUES (?,?)', (job['key'], json.dumps(job)))
        attribution.attach(db, [w], datetime(2026, 12, 12))
    return attribution.summarize([w], counts)['limits'][0]


def test_only_timely_matching_rankings_contribute_and_each_stock_is_counted_once():
    w = window()
    job = prediction(w)
    result = attach(w, job)
    assert w['ranking']['order'] == list('abcd')
    assert result['paired'] == 1 and result['withoutBest'] is None
    assert result['lift'] == pytest.approx(.01 - .0175)
    assert result['stages']['outside']['strong'] == result['stages']['lower']['strong'] == 1
    assert result['stages']['rejected']['weak'] == result['stages']['top']['weak'] == 1
    assert sum(r['count'] for r in result['stages'].values()) == 6
    del w['rows'][0]['return']
    result = attach(w, job)
    assert not result['paired'] and result['stages']['top']['settled'] == 2
    assert result['stages']['lower']['strong'] == 1


@pytest.mark.parametrize('changes', [{'snapshotAt': '2026-12-10T14:21:00'}, {'status': 'FAILED'},
                                     {'finishedAt': '2026-12-10T14:35:00'}, {'candidates': []},
                                     {'finishedAt': '2026-12-13T14:32:00'}])
def test_do_not_attribute_unmatched_windows_to_bad_ranks(changes):
    w = window()
    result = attach(w, {**prediction(w), **changes})
    assert not result['paired'] and result['stages']['unscored']['count'] == 4


def test_missing_or_prior_values_do_not_acquire_ranks_by_code():
    w = window()
    job = prediction(w)
    a, b, c, d = job['results']
    a['direction']['selectedModel'] = 'PRIOR'
    b['direction']['target'] = 'LEGACY'
    c['evidenceKind'] = 'RETROSPECTIVE'
    d['direction']['upProbability'] = 1.2
    result = attach(w, job)
    assert w['ranking']['status'] == 'NO_SCORE'
    assert result['stages']['unscored']['count'] == 4
    assert not result['stages']['top']['count']
