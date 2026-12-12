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
    assert data["end"] == DAYS[2]
    assert [r["rule"] for r in data["rows"]] == [
        "ORIGINAL", "TRAIL", "FADE", "LOSS", "CONFIRM", "DELAY", "VOL_TRAIL", "STAGED", "NO_REFILL"]
    selection = cross_comparison.development_reference(tmp_path, parent_info, "SELECTION", cutoff.replace(hour=1))
    assert [r["rule"] for r in selection["rows"]] == [
        "ORIGINAL", "QUALITY", "ROTATE", "PERSIST", "DECAY_ROTATE", "TILT", "QUALIFIED"]
    for axis, expected in (("CASH_QUALITY", ["ORIGINAL", "QUALITY", "GROWTH"]),
                           ("DURABLE", ["ORIGINAL", "DURABLE"]),
                           ("REENTRY", ["ORIGINAL", "REENTRY"]),
                           ("BUDGET", ["ORIGINAL", "REGIME", "REGIME_NEW"]),
                           ("FAIR_GROWTH", ["ORIGINAL", "DURABLE", "PEER_VALUE", "FAIR_GROWTH"]),
                           ("MARGINAL", ["ORIGINAL", "REGIME_NEW", "BUFFER", "RECOVERY"]),
                           ("CONCENTRATION", ["ORIGINAL", "TWO", "FOUR", "WINNER"]),
                           ("PEER_TREND", ["ORIGINAL", "INDUSTRY"]),
                           ("DURATION", ["ORIGINAL", "EXTEND", "SHORTEN", "DURATION"])):
        sample = cross_comparison.development_reference(tmp_path, parent_info, axis, cutoff.replace(hour=1))
        assert [r["rule"] for r in sample["rows"]] == expected


def test_environment_uses_full_market_contemporaneous_breadth_and_consecutive_index_closes():
    from finscope_market_data.paper.cross_timing import environment, Regime
    import pandas as pd

    dates = pd.bdate_range("2026-11-02", periods=23).strftime("%Y-%m-%d").tolist()
    day = dates[20]
    panel = SimpleNamespace(index={d: 100. for d in dates}, members={day: range(200)})
    rows = {str(n): {"relative_momentum_20": .1 if n < 49 else -.1} for n in range(100)}
    panel.index[day] = 99.
    panel.index[dates[-1]] = 999.
    state = environment(panel, day, rows)
    assert state.regime == Regime.WEAK and state.index5 == pytest.approx(-.01) and state.breadth == .49
    rows["49"]["relative_momentum_20"] = .3
    assert environment(panel, day, rows).regime == Regime.MIXED
    rows["50"]["relative_momentum_20"] = .3
    panel.index[day] = 101.
    assert environment(panel, day, rows).regime == Regime.STRONG
    rows["50"]["relative_momentum_20"] = None
    assert environment(panel, day, rows).regime == Regime.UNKNOWN
    del panel.index[dates[3]]
    assert environment(panel, day, rows).index20 is None


@pytest.mark.parametrize("rule", [Rule.MARKET, Rule.ADAPTIVE])
def test_weak_market_reserves_cash_without_redistributing_or_selling_existing_positions(rule):
    from finscope_market_data.paper.cross_timing import Regime

    state = SimpleNamespace(regime=Regime.WEAK)
    trial = Variant(parent(), rule, None, {}, {DAYS[0]: state})
    weights = {A: .2, B: .3, C: .4}
    rows = {B: dict(return_1=.02, momentum_5=.03), C: dict(return_1=0, momentum_5=-.01)}
    assert trial.allow_targets(DAYS[0], weights, {A: {}}, rows) == {A: .2, C: .4}
    assert trial.signals[DAYS[0]] == [dict(kind="SKIP", code=B, weight=.3)]
    assert trial.allow_targets(DAYS[1], weights, {}, rows) == {A: .2, B: .3, C: .4}
    assert trial.allow_targets(DAYS[0], None, {}, rows) is None


@pytest.mark.parametrize("rule", [Rule.CONFIRM, Rule.ADAPTIVE])
def test_profit_exit_can_wait_for_relative_weakness_but_has_a_hard_limit(rule):
    closes = dict(zip(DAYS, [(100, v, "QFQ", 1) for v in [110, 106, 106, 103.4]]))
    panel = SimpleNamespace(prices={"SH:" + A: closes})
    trial = Variant(parent(), rule, panel, {}, {d: SimpleNamespace(index5=.01) for d in DAYS})
    assert not trial.exits(DAYS[0], position(110), {})
    assert not trial.exits(DAYS[1], position(106), {A: {"momentum_5": .02}})
    assert trial.signals[DAYS[1]][0]["kind"] == "DEFER"
    assert trial.exits(DAYS[2], position(106), {A: {"momentum_5": .01}}) == {A}
    assert trial.exits(DAYS[3], position(103.4), {A: {"momentum_5": .02}}) == {A}
    trial.market.clear()
    assert trial.exits(DAYS[1], position(106), {}) == {A}


def test_reentry_waits_five_decisions_after_sale_not_signal_or_partial_fill():
    panel = SimpleNamespace(prices={"SH:" + A: dict(zip(DAYS, [(100, v, "QFQ", 1) for v in [110, 106, 105, 104]]))},
                            features=SimpleNamespace(dates={d: i for i, d in enumerate(DAYS)}))
    trial = Variant(parent(), Rule.DELAY, panel, {})
    for i, held in enumerate((position(110), position(106), position(105), {})):
        plan = trial.decide_cross_section({A: {}}, DAYS[i], capital=10000, control=False,
                                          portfolio=dict(positionDetails=held))
        assert (A in plan.ranked) == (i in (0, 3))
        if i < 3:
            assert not trial.delay.resume
    for session in range(3, 9):
        trial.delay.settle({}, session)
        result = trial.allow_targets(str(session), {A: .4, B: .2}, {}, {})
        assert result == ({B: .2} if session < 8 else {A: .4, B: .2})


def test_close_signals_use_only_next_open_outcomes_and_no_invented_exit_at_end():
    from finscope_market_data.paper.cross_timing import execution_outcomes

    signals = {d: [dict(kind="EXIT", code=A)] for d in DAYS}
    orders = [dict(side="SELL", code=A, at=DAYS[1], quantity=100, fillStatus="PARTIAL"),
              dict(side="SELL", code=A, at=DAYS[2], fillStatus="UNFILLED"),
              dict(side="BUY", code=A, at=DAYS[3], quantity=100, fillStatus="FILLED")]
    execution_outcomes(DAYS, signals, orders)
    assert [signals[d][0]["outcome"] for d in DAYS] == ["PARTIAL", "UNFILLED", "NO_ORDER", "SAMPLE_END"]
    assert signals[DAYS[0]][0]["shares"] == 100


def test_held_name_outside_screen_uses_its_own_history_and_yields_to_parent_exit():
    import pandas as pd

    prices = {"SH:" + A: dict(zip(DAYS, [(10, v, "QFQ", 10) for v in (11., 10.6, 10.6, 10.6)]))}
    features = SimpleNamespace(technical=lambda day, keys: pd.DataFrame(
        {"momentum_5": [.05 if day == DAYS[1] else float("nan")]}, index=keys))
    panel = SimpleNamespace(prices=prices, features=features)
    trial = Variant(parent(), Rule.CONFIRM, panel, {}, {d: SimpleNamespace(index5=.01) for d in DAYS})
    assert not trial.exits(DAYS[0], position(110), {})
    assert not trial.exits(DAYS[1], position(106), {})
    assert trial.exits(DAYS[2], position(106), {}) == {A}
    assert trial.signals[DAYS[2]][0]["stock5"] is None
    trial.parent.decide_cross_section = lambda *a, **kw: {}
    assert trial.decide_cross_section({}, DAYS[3], capital=10000, control=False,
                                      portfolio=dict(positionDetails=position(106))) == {}
    assert not trial.signals[DAYS[3]]


@pytest.mark.parametrize("rule", [Rule.REBOUND, Rule.FLEX])
def test_weak_rebound_requires_a_broad_advance_and_only_releases_new_targets(rule):
    from finscope_market_data.paper.cross_timing import environment, Regime
    import pandas as pd

    dates = pd.bdate_range("2026-11-02", periods=22).strftime("%Y-%m-%d").tolist()
    day = dates[20]
    panel = SimpleNamespace(index=dict.fromkeys(dates, 100.), members={day: range(150)})
    panel.index[dates[19]] = 94.
    panel.index[day] = 95.
    panel.index[dates[-1]] = 1.
    rows = {str(i): dict(relative_momentum_20=-.04, return_1=.01 if i < 50 else -.01) for i in range(100)}
    close = environment(panel, day, rows)
    assert close.regime == Regime.WEAK and close.breadth1 == .5 and not close.rebound
    rows["50"]["return_1"] = .01
    state = environment(panel, day, rows)
    assert state.rebound and state.breadth1 == .51 and state.index1 == pytest.approx(95/94-1)
    trial = Variant(parent(), rule, panel, {}, {day: state})
    weights = {A: .3, B: .4, C: .2}
    screen = {B: dict(return_1=-.01, momentum_5=-.02), C: dict(return_1=.01, momentum_5=-.03)}
    assert trial.allow_targets(day, weights, {A: {}}, screen) == weights
    assert trial.signals[day] == [dict(kind="RELEASE", code=B, weight=.4)]
    panel.index[day] = 94.
    assert not environment(panel, day, rows).rebound
    rows["51"]["return_1"] = None
    panel.index[day] = 95.
    incomplete = environment(panel, day, rows)
    assert incomplete.breadth1 is None and not incomplete.rebound
    trial.market[day] = incomplete
    assert trial.allow_targets(day, weights, {A: {}}, screen) == {A: .3, C: .2}


@pytest.mark.parametrize("sigma,limit", [(.01, .02), (.03, .045), (.1, .06), (None, .03), (float("nan"), .03)])
def test_dynamic_stop_locks_at_peak_and_cannot_widen_on_the_way_down(sigma, limit):
    closes = dict(zip(DAYS, [(10, v, "QFQ", 1) for v in (110, 120, 120 * (1-limit), 100)]))
    trial = Variant(parent(), Rule.VOL_TRAIL, SimpleNamespace(prices={"SH:" + A: closes}), {})
    assert not trial.exits(DAYS[0], position(110), {A: dict(volatility_20=.04)})
    assert not trial.exits(DAYS[1], position(120), {A: dict(volatility_20=sigma)})
    assert trial.exits(DAYS[2], position(120*(1-limit)), {A: dict(volatility_20=.2)}) == {A}
    assert trial.signals[DAYS[2]][0]["limit"] == limit
    assert trial.signals[DAYS[2]][0]["kind"] == "EXIT"
    trial.exits(DAYS[2], {}, {})
    assert not trial.exits(DAYS[3], position(100), {A: dict(volatility_20=.1)})


def test_variable_stop_defers_fixed_threshold_until_locked_distance_and_honours_parent():
    closes = dict(zip(DAYS, [(10, v, "QFQ", 1) for v in (110, 106, 104, 103)]))
    trial = Variant(parent(), Rule.FLEX, SimpleNamespace(prices={"SH:" + A: closes}), {})
    assert not trial.exits(DAYS[0], position(110), {A: dict(volatility_20=.04)})
    assert not trial.exits(DAYS[1], position(106), {A: dict(volatility_20=.01)})
    assert trial.signals[DAYS[1]][0]["kind"] == "DEFER"
    assert trial.signals[DAYS[1]][0]["volatility20"] == .04
    trial.parent.decide_cross_section = lambda *a, **kw: {}
    assert trial.decide_cross_section({A: {}}, DAYS[2], capital=10000, control=False,
                                      portfolio=dict(positionDetails=position(104))) == {}
    assert not trial.signals[DAYS[2]]


def test_rotation_and_admission_match_their_own_next_open_legs():
    from finscope_market_data.paper.cross_timing import execution_outcomes

    signals = {DAYS[0]: [dict(kind="ROTATE", code=A, candidate=B), dict(kind="RELEASE", code=C)],
               DAYS[1]: [dict(kind="KEEP", code=B, candidate=A)], DAYS[3]: [dict(kind="RELEASE", code=B)]}
    orders = [dict(side=side, code=code, at=DAYS[1], quantity=qty, fillStatus=state)
              for code, side, state, qty in ((A, "SELL", "PARTIAL", 100), (B, "BUY", "UNFILLED", 0),
                                             (C, "BUY", "FILLED", 200))]
    execution_outcomes(DAYS, signals, orders)
    rotate, release = signals[DAYS[0]]
    assert rotate["shares"] == 100 and rotate["outcome"] == "PARTIAL"
    assert rotate["purchase"]["outcome"] == "UNFILLED"
    assert release["shares"] == 200 and "outcome" not in signals[DAYS[1]][0]
    assert signals[DAYS[3]][0]["outcome"] == "SAMPLE_END"
