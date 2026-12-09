import json
from datetime import datetime
from pathlib import Path

from finscope_market_data.overnight.quant_factors import TARGET, factor_context, rank_window, visible_window
from finscope_market_data.overnight.quant_factor_evaluation import paired_returns
from finscope_market_data.overnight.store import OvernightStore


def archive(directory, day, received):
    values = {'relative_momentum_20': .2, 'volatility_20': .03, 'amount_ratio_20': 1.2}
    sample = {'as_of_date': day, 'retrieved_at': received, 'candidates': [
        {'code': '600001', 'factors': values},
        {'code': '600002', 'factors': {**values, 'volatility_20': .08}}]}
    (directory / f'{day}.json').write_text(json.dumps(sample))


def test_uses_published_members_and_ranks_within_the_entire_pool(tmp_path):
    archive(tmp_path, '2026-12-08', '2026-12-08T15:50')
    archive(tmp_path, '2026-12-09', '2026-12-09T15:45')
    codes = ['600001.SH', '600003.SH']
    at = datetime.fromisoformat('2026-12-09T14:45')
    ctx = factor_context(tmp_path, at, codes)
    assert ctx['poolDay'] == '2026-12-08' and ctx['poolSize'] == 2
    assert ctx['stocks'][codes[0]]['percentiles'] == {
        'relative_momentum_20': .75, 'volatility_20': 1., 'amount_ratio_20': .75}
    assert codes[1] not in ctx['stocks']
    assert factor_context(tmp_path, at.replace(hour=15, minute=15), codes, after_close=True)['poolDay'] == '2026-12-08'
    assert factor_context(tmp_path, at.replace(hour=16), codes, after_close=True)['poolDay'] == '2026-12-09'
    archive(tmp_path, '2026-12-08', '2026-12-09T16:00')
    assert factor_context(tmp_path, at, codes)['poolDay'] is None


def test_same_candidates_missing_factors_priors_and_late_replays(tmp_path):
    archive(tmp_path, '2026-12-08', '2026-12-08T16:00')
    codes = ['600001.SH', '600002.SH', '600003.SH', '600004.SH', '600005.SH']
    candidates = [{'instrumentCode': c} for c in codes]
    results = [{'instrumentCode': c, 'reportId': c, 'evidenceKind': 'FORWARD', 'direction': {
        'target': TARGET, 'selectedModel': 'PRIOR' if i == 3 else 'TREE', 'upProbability': p}}
        for i, (c, p) in enumerate(zip(codes, [.52, .52, .59, .8, .9]))]
    results[-1]['evidenceKind'] = 'RETROSPECTIVE'
    ctx = factor_context(tmp_path, datetime.fromisoformat('2026-12-09T14:45'), codes)
    out = rank_window(ctx, candidates, results, 'FORWARD')
    rows = {r['code']: r for r in out['rows']}
    assert len(rows) == 5 and out['eligibleCount'] == 3 and out['scoredCount'] == 2
    assert rows[codes[0]]['baseRank'] == 2 and rows[codes[1]]['baseRank'] == 3
    assert rows[codes[0]]['score'] > rows[codes[1]]['score']
    assert rows[codes[2]]['score'] == 1 and rows[codes[2]]['factorScore'] is None
    assert rows[codes[3]]['quantRank'] is None and rows[codes[4]]['baseRank'] is None
    job = dict(key='2026-12-09|TAIL|14:45', phase='PREDICT', mode='TAIL_ENTRY', signalDate='2026-12-09',
               cutoff='14:45', snapshotAt='2026-12-09T14:40', finishedAt='2026-12-09T14:46',
               candidates=candidates, results=results)
    assert visible_window(tmp_path, job)['origin'] == 'REPLAY'
    assert visible_window(tmp_path, {**job, 'finishedAt': '2026-12-09T14:50'}) is None
    assert visible_window(tmp_path, {**job, 'key': '2026-12-09|RECOVERY|14:45'}) is None
    assert visible_window(Path('/unused'), {**job, 'quantFactors': out}) is out


def test_pairing_uses_frozen_top_three_before_outcomes_and_requires_common_cost(tmp_path):
    store = OvernightStore(tmp_path / 'overnight.db')
    rows = [dict(reportId=str(i), baseRank=i, quantRank=q) for i, q in enumerate([1, 2, 4, 3], 1)]
    with store.connect() as db:
        for i in range(1, 5):
            db.execute('INSERT INTO overnight_prediction VALUES(?,?,?,?,?)', (str(i), str(i), '', '{"costBps":20}', '{}'))
            targets = [{'target': 'CLOSE', 'actualNetReturn': i / 100}]
            if i < 4:
                targets.append({'target': '10:00', 'actualNetReturn': .03})
            db.execute('INSERT INTO overnight_outcome VALUES(?,?,?)', (str(i), '', json.dumps(dict(targets=targets))))
        pair = paired_returns(db, rows)
        assert set(pair) == {'CLOSE'} and pair['CLOSE']['changed']
        assert pair['CLOSE']['base'] == .02 and pair['CLOSE']['quant'] == (1+2+4)/300
        db.execute("UPDATE overnight_prediction SET payload='{\"costBps\":10}' WHERE id='3'")
        assert not paired_returns(db, rows)
