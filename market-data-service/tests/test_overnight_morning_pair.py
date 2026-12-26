from copy import deepcopy
from datetime import datetime, timedelta
import importlib.util
import json
from pathlib import Path

import pytest

from finscope_market_data.overnight import morning_pair, morning_pool, v2_evaluation
from test_overnight_morning_pool import DAY, sample

spec = importlib.util.spec_from_file_location(
    'morning_pair_cli', Path(__file__).parents[1] / 'scripts/evaluate_morning_pair.py')
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)


def test_two_cutoffs_average_only_same_day_same_cost_same_stock_and_keep_late_settlement():
    early = sample(values=[.8] * 6)
    late = sample('14:45', values=[.4] * 6)
    late['selectionReview']['calibration'][0]['actual'] = None
    prior = sample(day='2026-09-09', values=[.1] * 6)
    other_cost = sample('14:45', cost=30, values=[.4] * 6)
    inputs = [other_cost, late, prior, early]
    before = deepcopy(inputs)
    result = morning_pair.replay(inputs)
    assert inputs == before
    assert result == morning_pair.replay(inputs[::-1])
    assert not result['eligible'] and not result['prospective']
    common, other = result['groups']
    assert common['bothIssued'] == 6 and other['bothIssued'] == 0
    assert common['paired']['forecasts'] == 12 and common['paired']['samples'] == 11
    assert common['late']['missing'] == common['paired']['unscoredChanges'] == 1
    assert common['paired']['broken'] == 5 and common['incremental']['broken'] == 5
    assert common['single']['trial']['called'] == other['paired']['trial']['called'] == 0
    assert common['paired']['trial']['called'] == 5
    text = cli.markdown({**result, 'through': DAY, 'parentSource': 'FROZEN'})
    assert '原概率来自当时冻结' in text and '事后计算' in text


def test_missing_and_outside_names_still_enter_original_mean_without_retroactive_changes():
    early = sample(values=[.9, .35, .35, .35, .35, .35])
    late = sample('14:45', values=[.48] * 6)
    early['selectionReview']['calibration'] = []
    early['study']['morningMove']['rows'].reverse()
    late['selectionReview']['calibration'][0]['actual'] = .02
    before = morning_pair.replay([early, late])['groups'][0]['paired']
    assert before['fixed'] == 1 and before['trial']['hits'] == 1
    change, = before['history'][0]['changes']
    expected = morning_pool.probabilities([.9, .35, .35, .35, .35, .35])[0]
    assert change['trial'] == pytest.approx((.48 + expected) / 2)
    late['selectionReview']['calibration'].pop(0)
    after = morning_pair.replay([early, late])['groups'][0]['paired']
    assert after['outsideOriginal'] == 1 and after['fixed'] == 0
    assert after['history'][0]['changes'][0]['trial'] == change['trial']


def test_exact_neutral_tie_is_not_a_rise_and_a_mixed_archive_fails_closed():
    early = sample(values=[.75] * 6)
    late = sample('14:45', values=[.25] * 6)
    assert morning_pair.replay([early, late])['groups'][0]['paired']['trial']['called'] == 0
    with pytest.raises(ValueError, match='duplicate'):
        morning_pair.replay([early, deepcopy(early)])
    late['selectionReview']['morningId'] = 'wrong'
    with pytest.raises(ValueError, match='Unverified'):
        morning_pair.replay([early, late])


def test_daily_selection_breakdown_does_not_claim_unchanged_order_captured_more_rises():
    days = [datetime.fromisoformat(DAY) + timedelta(days=i) for i in range(28)]
    entries = [sample(day=d.date().isoformat()) for d in days if d.weekday() < 5]
    result = morning_pair.replay(entries)
    single = result['groups'][0]['single']
    effect = single['selectionEffect']
    assert effect['days'] == 20 and effect['gain'] == 20
    assert effect['gainBlockInterval95'] == pytest.approx([1 / 6, 1 / 6])
    assert single['fixedQuota']['replaced'] == single['fixedQuota']['confirmedGain'] == 0
    text = cli.markdown({**result, 'through': entries[-1]['day'], 'parentSource': 'REPLAY'})
    assert '判涨数量与选股' in text and '五日分块' in text
    assert '| 同档收缩 | +20 | +13.33 | +6.67 | 40 | 0 | 0 |' in text
    partial = morning_pair.replay(entries[:-1])
    assert '五日分块' not in cli.markdown({**partial, 'through': entries[-1]['day'], 'parentSource': 'REPLAY'})


def test_archived_windows_must_be_unique_and_no_later_than_the_review(tmp_path):
    cut = datetime.fromisoformat('2026-09-11T19:00')
    path = tmp_path / 'history.json'
    summary = {'version': v2_evaluation.VERSION, 'origin': 'REPLAY', 'through': cut.isoformat()}
    report = {'summary': summary, 'windows': [sample()]}
    path.write_text(json.dumps(report))
    assert list(cli._replayed(path, cut)) == [(DAY, '14:30')]
    with pytest.raises(ValueError, match='future'):
        cli._replayed(path, cut.replace(hour=17))
    report['windows'].append(sample())
    path.write_text(json.dumps(report))
    with pytest.raises(ValueError, match='Duplicate'):
        cli._replayed(path, cut)


def test_no_parent_gives_empty_research_result_without_creating_a_database(tmp_path, monkeypatch):
    database = tmp_path / 'audit.db'
    now = datetime(2026, 12, 26)
    with pytest.raises(cli.sqlite3.OperationalError):
        cli.evaluate(database, now)
    assert not database.exists()
    database.touch()

    def empty(db, through):
        assert db.execute('pragma query_only').fetchone()[0] == 1
        return {}

    monkeypatch.setattr(cli.v2_evaluation, 'frozen', empty)
    report = cli.evaluate(database, now)
    assert not report['groups'] and not report['prospective']
    assert '没有符合条件' in cli.markdown(report)
