from copy import deepcopy
from datetime import datetime, timedelta
import json

import pytest

from finscope_market_data.overnight import return_distribution, tail_holdout, tail_selection_review as review
from finscope_market_data.overnight import v2_evaluation, v2_ranking
from test_overnight_automation import flow
from test_overnight_selection import sample

DECISION = datetime(2026, 12, 18, 14, 30)
ORIGINAL = datetime(2026, 12, 20, 11)
DUE = datetime(2026, 12, 21, 10)


@pytest.fixture
def pending(flow, monkeypatch):
    store = flow[0].service.store
    data, live = sample()
    study = v2_ranking.study(data, DECISION, live, 20)
    original = [{'code': r['code'], 'reportId': r['reportId'], 'expected': r['forecasts']['10:00']['JOINT']}
                for r in live]
    monkeypatch.setattr(review, 'reference', lambda *_: ('JOINT', original))
    entry = {'day': '2026-12-18', 'cutoff': '14:30', 'study': study}
    for row in live:
        row['labels'] = {}
    with store.connect() as db:
        review.attach(db, entry, live, ORIGINAL)
        selection, _ = review.summarize(db, [entry], ORIGINAL, replay=True)
    tail_holdout.bind(selection, [entry])
    summary = {'origin': 'REPLAY', 'through': ORIGINAL.isoformat(), 'version': v2_ranking.VERSION,
               'distribution': {'version': return_distribution.VERSION}, 'selection': selection}
    directory = store.path.parent / 'overnight-v2'
    directory.mkdir()
    path = directory / ORIGINAL.strftime('%Y%m%d-%H%M%S-%f.json')
    path.write_text(json.dumps({'summary': summary, 'windows': [entry]}))
    (directory / 'summary.json').write_text(json.dumps(summary))

    def panel(db, through, *, window_keys):
        assert through > DUE and window_keys == {('2026-12-18', '14:30')}
        return {('2026-12-18', '14:30'): live}

    def forbidden(*args, **kwargs):
        pytest.fail('Reloading a held-out list must never refit or rebuild the original order')

    monkeypatch.setattr(tail_holdout, 'read_panel', panel)
    monkeypatch.setattr(v2_evaluation, 'study', forbidden)
    monkeypatch.setattr(review, 'reference', forbidden)
    return store, path, live


def test_reading_after_maturity_joins_only_new_observations_without_promotion(pending):
    store, path, live = pending
    frozen = path.read_bytes()
    result = v2_evaluation.dashboard(store, DUE)
    initial = result['replay']['selection']['groups'][0]
    assert initial['scores']['missing'] == {'NOT_DUE': len(live)} and 'settledThrough' not in initial
    for row in live[1:]:
        row['labels']['10:00'] = (DUE.isoformat(), .01)
    first = v2_evaluation.dashboard(store, DUE + timedelta(minutes=1))['replay']['selection']['groups'][0]
    assert first['top']['pending'] == 1 and first['scores']['missing'] == {'NOT_OBSERVED': 1}
    live[0]['labels']['10:00'] = ((DUE + timedelta(minutes=2)).isoformat(), -.03)
    through = DUE + timedelta(minutes=3)
    result = v2_evaluation.dashboard(store, through)
    assert not result['forward']['selection']['groups']
    assert result['replay']['through'] == ORIGINAL.isoformat()
    updated = result['replay']['selection']['groups'][0]
    assert updated['segment'] == 'HOLDOUT' and updated['settledThrough'] == through.isoformat()
    assert updated['history'][0]['lists'] == initial['history'][0]['lists']
    assert updated['top']['paired'] == 1 and updated['top']['original']['profit'] == pytest.approx(2 / 3)
    assert updated['top']['selected']['profit'] == 1
    assert path.read_bytes() == frozen
    assert json.loads((path.parent / 'summary.json').read_bytes())['selection']['groups'][0] == initial


def test_archive_mismatch_or_changed_identity_preserves_dated_snapshot(pending):
    store, path, live = pending
    original = json.loads(path.read_bytes())
    through = DUE + timedelta(minutes=5)
    archived = original['summary']['selection']['groups']

    def unchanged():
        result = v2_evaluation.dashboard(store, through)
        assert result['replay']['selection']['refreshError']
        assert result['replay']['selection']['groups'] == archived
        assert 'selectionError' not in result['forward']

    changed = deepcopy(original)
    changed['windows'][0]['selectionReview']['pairs']['3']['lists']['original'] = {'8': 1}
    path.write_text(json.dumps(changed))
    unchanged()
    path.write_text(json.dumps(original))
    live[0]['reportId'] = 'wrong'
    unchanged()
    path.unlink()
    unchanged()


def test_known_first_return_cannot_be_replaced_by_a_price_revision(flow):
    window = {'day': '2026-12-18', 'records': [{'code': 'a', 'actual': .01}], 'pairs': {}}
    live = [{'code': 'a', 'reportId': 'a', 'labels': {'10:00': (DUE.isoformat(), -.02)}}]
    through = DUE + timedelta(days=1)
    with flow[0].service.store.connect() as db:
        with pytest.raises(ValueError, match='First published'):
            review.join_outcomes(db, window, live, through)
        live[0]['actionKnownAt'] = (DUE + timedelta(hours=12)).isoformat()
        review.join_outcomes(db, window, live, through)
    assert window['issues'] == {'a': 'EX_DATE'} and window['records'][0]['actual'] is None
