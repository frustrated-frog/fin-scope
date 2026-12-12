from datetime import datetime
from types import SimpleNamespace

import pytest

from finscope_market_data.paper import cross_comparison, cross_flows, cross_variants
from finscope_market_data.paper.alpha_daily import save
from finscope_market_data.paper.cross_allocation import RankedTargets
from finscope_market_data.paper.cross_variants import Rule, Variant
from finscope_market_data.paper.engine import SHANGHAI

A, B, C = "600001", "600002", "600003"
DAYS = ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"]


def parent():
    plan = RankedTargets(ranked=[A, B, C], slots=1, exposure=.8, minimumHold=3,
                         expectedReturns={A: .02, B: .03, C: .01})
    return SimpleNamespace(decide_cross_section=lambda *a, **kw: plan)


@pytest.mark.parametrize("rule,expected", [(Rule.CHASE, [A, B]), (Rule.STABLE, [A, C]),
                                            (Rule.PULLBACK, [A, C]), (Rule.ORIGINAL, [A, B, C])])
def test_entry_only_changes_new_candidates_and_retains_forecasts(rule, expected):
    trial = Variant(parent(), rule, None, {})
    rows = {A: {}, B: dict(return_1=.01, momentum_5=.02),
            C: dict(return_1=0., momentum_5=-.01, relative_momentum_20=.03)}
    result = trial.decide_cross_section(rows, DAYS[0], capital=10000, control=True, portfolio={"positionDetails": {A: {}}})
    assert result.ranked == expected and list(result.expectedReturns) == expected
    assert result.minimumHold == 3 and result.exposure == .8


def position(price):
    return {A: dict(averageCost=100., price=price, stale=False)}


def test_trailing_uses_comparable_closes_and_resets_between_holdings():
    prices = dict(zip(DAYS, [(10, v, "QFQ", 10) for v in (10.6, 10.5, 10.26, 10.)]))
    trial = Variant(parent(), Rule.TRAIL, SimpleNamespace(prices={"SH:" + A: prices}), {})
    assert not trial.exits(DAYS[0], position(106), {})
    assert not trial.exits(DAYS[1], position(104), {})
    assert trial.exits(DAYS[2], position(102), {}) == {A}
    assert not trial.exits(DAYS[2], {}, {})
    assert not trial.exits(DAYS[3], position(100), {})


def test_fading_trend_and_loss_skip_missing_and_stale_marks():
    trial = Variant(parent(), Rule.FADE, None, {})
    assert not trial.exits(DAYS[0], position(93), {A: {"momentum_5": -.02}})
    assert trial.exits(DAYS[0], position(101), {A: dict(momentum_5=-.02, relative_momentum_20=0)}) == {A}
    trial = Variant(parent(), Rule.LOSS, None, {})
    assert trial.exits(DAYS[0], position(94), {}) == {A}
    assert not trial.exits(DAYS[0], position(94.01), {})
    assert not trial.exits(DAYS[0], {A: dict(stale=True, averageCost=100., price=92)}, {})


def test_flow_excludes_conflicts_and_never_uses_same_day_or_a_gap(tmp_path):
    def point(day, value):
        return SimpleNamespace(symbol=A, observed_at=datetime.fromisoformat(day).replace(tzinfo=SHANGHAI),
                               main_net_inflow=value)
    data = SimpleNamespace(daily_points=[point(DAYS[0], 7), point(DAYS[1], 2), point(DAYS[1], 1),
                                        point(DAYS[2], 99), point(DAYS[3], 100)])
    values = cross_flows.observation_values(data, A, DAYS[2])
    assert values == {DAYS[0]: 7, DAYS[2]: 99}
    end = DAYS[-1]
    path = tmp_path / "strategy-trials" / "daily-flow" / end
    path.mkdir(parents=True)
    save(path / (A + ".json"), dict(code=A, through=end, values=values))
    sessions = {d: {"ready": [A]} for d in DAYS}
    assert cross_flows.lagged(tmp_path, sessions, end, DAYS) == {(DAYS[1], A): (DAYS[0], 7), (end, A): (DAYS[2], 99)}
    assert not cross_flows.lagged(tmp_path, sessions, end, [DAYS[0], DAYS[2]])


def test_quality_uses_lagged_turnover_weak_market_and_keeps_missing_slots(monkeypatch):
    assert cross_variants.industry_strength({i: dict(industry="银行", relative_momentum_20=i)
                                            for i in range(7)}) == {}
    panel = SimpleNamespace(prices={"SH:" + c: {DAYS[0]: (1, 1, "QFQ", 1, value)}
                                  for c, value in [(A, 10), (C, 100)]})
    rows = {A: dict(industry="甲", cash_roa_ttm=.1), B: dict(industry="乙", roe=.7),
            C: dict(industry="乙", cash_roa_ttm=.2)}
    flows = {(DAYS[1], c): (DAYS[0], value) for c, value in [(A, 2), (B, 7), (C, 3)]}
    for move, expected in [(.01, [A, B, C]), (-.01, [C, B, A])]:
        monkeypatch.setattr(cross_variants, "_index_move", lambda *_: move)
        scores = cross_variants.quality_scores(panel, DAYS[1], rows, {"甲": .1, "乙": .05}, flows)
        assert B not in scores
        assert cross_variants.rerank([A, B, C], {}, scores) == [A, B, C]
        assert sorted(scores, key=scores.get, reverse=True) == [c for c in expected if c != B]
    assert cross_variants.rerank([A, B, C], {}, {A: 0, C: 1}) == [C, B, A]
    assert cross_variants.rerank([A, B, C], {A: {}}, {A: 0, C: 1}) == [A, B, C]


def test_replay_rejects_changed_shortlist_and_foreign_archives(tmp_path):
    panel = SimpleNamespace(rows=lambda _: {A: {}})
    selection = SimpleNamespace(shortlist=lambda rows, _: rows)
    with pytest.raises(ValueError, match="初筛名单"):
        cross_comparison.inputs(panel, selection, DAYS, {}, {DAYS[0]: dict(ready=[B])})
    path = cross_comparison.path_for(tmp_path, 2)
    path.parent.mkdir()
    request = dict(programs=[dict(code="a")], capital=10000, researchDate=DAYS[-1])
    data = dict(job=2, asOf=DAYS[-1], created="today", capital=10000,
                phases={k: dict(flow=dict(candidates=3)) for k in cross_comparison.PHASES},
                fingerprint=cross_comparison.fingerprint(request["programs"][0]))
    assert cross_comparison.latest_job(tmp_path) is None
    save(path, data)
    save(path.with_name("daily-tmp.json"), {})
    assert cross_comparison.latest_job(tmp_path) == 2
    assert cross_comparison.summary(tmp_path, 2, request)["capital"] == 10000
    for change in (dict(programs=[dict(code="b")]), dict(capital=20000), dict(researchDate=DAYS[0])):
        assert cross_comparison.summary(tmp_path, 2, request | change) is None
    path.write_text("{")
    assert cross_comparison.summary(tmp_path, 2, request) is None


def test_development_reference_is_axis_specific_and_requires_prior_completion(tmp_path):
    path = cross_comparison.path_for(tmp_path, 2)
    path.parent.mkdir()
    parent_info = dict(job=2, program=dict(code="a"), capital=10000, through=DAYS[-1])
    phase = dict(flow=dict(candidates=3), start=DAYS[0], end=DAYS[2],
                 rows=[dict(rule=rule.name) for rule in Rule])
    cutoff = datetime.fromisoformat(DAYS[-1]).replace(tzinfo=SHANGHAI)
    save(path, dict(job=2, asOf=DAYS[-1], created=cutoff.isoformat(), capital=10000,
                    phases=dict(development=phase, holdout=dict(flow=dict(candidates=3))),
                    fingerprint=cross_comparison.fingerprint(parent_info["program"])))
    assert not cross_comparison.development_reference(tmp_path, parent_info, "EXIT", cutoff)
    data = cross_comparison.development_reference(tmp_path, parent_info, "EXIT", cutoff.replace(hour=1))
    assert data["end"] == DAYS[2] and [r["rule"] for r in data["rows"]] == ["ORIGINAL", "TRAIL", "FADE", "LOSS"]
