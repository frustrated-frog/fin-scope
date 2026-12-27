import gzip
import importlib.util
import json
from hashlib import sha256
from pathlib import Path
from statistics import pstdev

import pytest

from finscope_market_data.overnight import morning_call_balance as balance
from finscope_market_data.overnight import morning_call_balance_replay as replay, morning_pool
from test_overnight_morning_weekly import source

spec = importlib.util.spec_from_file_location(
    'balance_cli', Path(__file__).parents[1] / 'scripts/audit_morning_call_balance.py')
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)


def test_use_current_center_and_preceding_excess_only_without_moving_exact_neutrals():
    original = dict(a=.54, b=.47, c=.51, d=.6, e=.48, f=.5)
    before = original.copy()
    pooled = morning_pool.probabilities(list(original.values()))
    movement = pstdev(original.values()) * 6 / 54
    scores, count, status = balance.decide(original, 6)
    assert status == 'APPLIED' and scores['f'] == .5
    assert list(scores.values())[:-1] == pytest.approx([p - movement for p in pooled[:-1]])
    assert count == 6 + sum(v > .5 for v in scores.values()) - 3
    assert original == before
    low, _, _ = balance.decide(original, -6)
    assert low['a'] > scores['a'] and low['f'] == .5


@pytest.mark.parametrize('direction', [1, -1])
def test_exact_limit_is_allowed_and_overflow_keeps_the_whole_list(direction):
    values = [.49, .49] + [.75] * 6
    original = {str(i): p if direction == 1 else 1 - p for i, p in enumerate(values)}
    scores, count, status = balance.decide(original, 16 * direction)
    assert count == 18 * direction and status == 'APPLIED' and scores != original
    assert balance.decide(original, 17 * direction) == (original, 17 * direction, 'COUNT_LIMIT')


def test_short_constant_and_missing_lists_never_clear_the_count():
    for values in ([], [.5] * 8, [.49, .56, .65, .3, .24]):
        original = {str(i): p for i, p in enumerate(values)}
        assert balance.decide(original, -18) == (original, -18, 'NO_SPREAD')


@pytest.mark.parametrize('difference', [True, None, 1., -19, 19])
def test_invalid_previous_total_rejected_before_fallback(difference):
    with pytest.raises(ValueError):
        balance.decide({}, difference)


@pytest.mark.parametrize('original', [{'': .54}, {1: .52}, {'a': -1}, {'b': 1.001}, {'c': True},
                                      {'a': float('inf')}, {'a': float('nan')}, {'a': None}])
def test_invalid_originals_rejected(original):
    with pytest.raises(ValueError):
        balance.decide(original, 0)


def test_replay_freezes_latest_issues_and_never_uses_labels_to_change_calls(source):
    report = json.loads(source)
    before = replay.audit(report)
    assert json.loads(source) == report
    assert before['version'] == balance.VERSION and before['origin'] == 'REPLAY'
    assert before['calibrated'] is before['prospective'] is before['eligible'] is False
    assert [r['offset'] for r in before['plan']] == [17, 17, 2, 2, 2]
    for mode, values in before['modes'].items():
        counts = [0] * 21
        for j, day in enumerate(values['days']):
            paths = [day['weekly'], *day['fixed']]
            offsets = [before['plan'][j]['offset'], *range(20)]
            for i, (track, offset) in enumerate(zip(paths, offsets, strict=True)):
                entry = report['schedules'][offset]['groups'][mode]['days'][j]
                assert track['base'] == {r['code']: r['base'] for r in entry['latest']}
                assert (track['scores'], track['difference'], track['status']) == balance.decide(
                    track['base'], counts[i])
                counts[i] = track['difference']
        assert values['summary']['price']['fixed']['offsets'] == 20
    summary = before['modes']['price']['summary']['price']['weekly']['primary']
    assert summary['forecasts'] == 60 and summary['samples'] == 59
    for schedule in report['schedules']:
        for entry in schedule['groups']['price']['days']:
            for row in entry['latest']:
                row.update(price=None, trade=None)
    repeated = replay.audit(report)
    assert repeated['modes']['price']['days'] == before['modes']['price']['days']
    assert repeated['modes']['price']['summary']['price'] == {'weekly': None, 'fixed': None}


def test_week_switch_has_its_own_running_total_including_all_missing_results():
    def issues(low, high):
        return {'issued': [dict(code=str(i), cutoff='14:30', base=.4) for i in range(12)] +
                          [dict(code=str(i), cutoff='14:45', base=low if i < 6 else high) for i in range(12)]}

    plus, neutral = issues(.49, .75), issues(.5, .5)
    entries = [(plus, neutral) + (neutral,) * 18] * 2 + [(neutral, plus) + (neutral,) * 18] * 2
    plan = [dict(day=str(i), offset=i // 2) for i in range(4)]
    rows = replay._freeze(entries, plan)
    assert [r['weekly']['difference'] for r in rows] == [6, 12, 18, 18]
    assert rows[-1]['weekly']['status'] == 'COUNT_LIMIT'
    assert [r['difference'] for r in rows[-1]['fixed']] == [12, 12] + [0] * 18


@pytest.mark.parametrize('kind', ['duplicate', 'missing', 'different', 'future', 'invalid', 'incomplete'])
def test_reject_bad_replay_even_in_an_unused_schedule(source, kind):
    report = json.loads(source)
    schedule = report['schedules'][5]
    row = schedule['groups']['price']['days'][0]
    if kind == 'duplicate':
        row['issued'].append(row['issued'][0])
    elif kind == 'missing':
        row['latest'].pop()
    elif kind == 'different':
        row['latest'][0]['price'] = not row['latest'][0]['price']
    elif kind == 'future':
        schedule['fits'][0]['audit']['calibrationThrough'] = schedule['fits'][0]['asOf']
    elif kind == 'invalid':
        row['issued'][0]['base'] = 1.2
    else:
        report['schedules'].pop()
    with pytest.raises(ValueError):
        replay.audit(report)


def test_cli_preserves_parent_and_rejects_existing_output(source, tmp_path, monkeypatch):
    path = tmp_path / 'morning-scan.json.gz'
    dest = tmp_path / 'review.json'
    path.write_bytes(gzip.compress(source))
    monkeypatch.setattr('sys.argv', ['audit', '--replay', str(path), '--output', str(dest)])
    cli.main()
    original = dest.read_bytes()
    assert json.loads(original)['replayId'] == sha256(source).hexdigest()
    with pytest.raises(SystemExit):
        cli.main()
    assert dest.read_bytes() == original and gzip.decompress(path.read_bytes()) == source
