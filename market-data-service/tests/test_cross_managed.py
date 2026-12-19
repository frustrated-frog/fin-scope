from datetime import datetime
from types import SimpleNamespace

import pytest

from finscope_market_data.paper import cross_job, cross_live, cross_managed, cross_position_ledger, cross_protocol
from finscope_market_data.paper.engine import SHANGHAI, new_book
from finscope_market_data.paper.python_runtime import PythonStrategy


DAYS = ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"]


class Tape:
    def warm(self, required, fill):
        assert required == {"600001": DAYS[1:]}

    def actions(self, code, day):
        return []

    def openings(self, day, codes):
        quote = SimpleNamespace(name="甲", low=9., high=11., open=10., reference=10.,
                                prior_volume=10000, volume=2000)
        return dict.fromkeys(codes, quote)

    def closes(self, day, codes):
        return dict.fromkeys(codes, SimpleNamespace(close=11.))


@pytest.mark.parametrize("frozen", [True, False])
def test_reentry_context_uses_own_settled_fills_and_never_changes_frozen_parent(frozen):
    code = "600001"
    states = {}

    def decide(frame, day, *, portfolio, capital, control):
        states[day, control] = portfolio
        if not control and day == DAYS[0]:
            return {code: .1}
        return {}

    def unchanged(frame, day, *, portfolio, capital, control):
        assert "recentExits" not in portfolio
        return {}

    panel = SimpleNamespace(index=dict.fromkeys(DAYS, 100), opening=lambda *_: 10., close=lambda *_: 11.,
                            features=SimpleNamespace(dates={d: i for i, d in enumerate(DAYS)}))
    selection = SimpleNamespace(sessions={d: dict(ready=[code]) for d in DAYS})
    frames = {day: {code: {}} for day in DAYS if day != DAYS[2]}
    runtime = SimpleNamespace(decide_cross_section=decide)
    baseline = SimpleNamespace(decide_cross_section=unchanged) if frozen else None
    cross_managed.run_phase(panel, DAYS, SimpleNamespace(), runtime, 10000, selection, Tape(), frames,
                            daily=True, fill=False, baseline=baseline, daily_cycle="REENTRY")
    assert states[DAYS[1], False]["recentExits"] == {}
    assert states[DAYS[3], False]["recentExits"] == {code: dict(soldAt=DAYS[2], priorLow=0., today=0.)}
    if not frozen:
        assert states[DAYS[3], True]["recentExits"] == {}


@pytest.mark.parametrize("daily", [True, False])
def test_next_decision_receives_fills_not_fractional_targets_and_matches_forward_book(daily):
    states = {}
    rows = {"600001": {}}

    def decide(frame, day, *, portfolio, capital, control):
        assert capital == 10000
        states[day, control] = portfolio
        if control:
            return {}
        if day == DAYS[0]:
            return {"600001": .6}
        if day == DAYS[1]:
            return None
        return {}

    runtime = SimpleNamespace(decide_cross_section=decide)
    panel = SimpleNamespace(index=dict.fromkeys(DAYS, 100), opening=lambda *_: 10., close=lambda *_: 11.)
    selection = SimpleNamespace(sessions={d: dict(ready=list(rows)) for d in DAYS})
    screen, actual = cross_managed.run_phase(panel, DAYS, SimpleNamespace(), runtime, 10000,
                                             selection, Tape(), dict.fromkeys(DAYS, rows), daily=daily, fill=False)
    assert len(states) == 8
    assert screen["decisions"][DAYS[1]] == [None, {}]
    assert actual["curve"][1][1] != screen["curve"][1][1]
    assert actual["control"]["fills"] == 0
    if daily:
        pnl = actual["pnlAttribution"]
        assert pnl["difference"]["net"] == pytest.approx(actual["strategy"]["net"] * 10000)
        assert pnl["control"]["net"] == 0
        assert "trades" not in actual["tradeReview"] and "controlReview" not in actual
        assert actual["positionLedger"][DAYS[1]]["positionValues"] == {"600001": 1100.0}
        events = [[o for o in actual["orders"] if o["at"][:10] == day] for day in DAYS[1:]]
        cross_position_ledger.verify(actual, events, actual["positionLedger"])
        assert "positionLedger" not in cross_protocol.review_execution({"selection": {}, "dailyExecution": {"holdout": actual}})
        preview = actual.copy()
        cross_job.trim_execution(preview)
        assert "positionLedger" not in preview
    else:
        assert "positionLedger" not in actual
    state = states[DAYS[1], False]
    assert state["cash"] == 8994.5 and state["equity"] == 10094.5 and state["fees"] == 5
    assert state["positions"] == {"600001": 100}
    assert state["previousTargets"] == {"600001": .6}
    assert state["positionDetails"]["600001"]["sellable"] == 0
    after_retry = states[DAYS[2], False]["positionDetails"]["600001"]
    assert after_retry["shares"] == 200 and after_retry["sellable"] == 100
    assert after_retry["holdingCalendarDays"] == 1
    assert states[DAYS[3], True]["cash"] == 10000
    assert states[DAYS[3], False]["previousTargets"] == {}

    book = new_book(10000)
    end = datetime(2026, 12, 2, 9, 35, tzinfo=SHANGHAI)
    close = end.replace(hour=15, minute=0)
    cross_live.freeze_weights(book, {"600001": .6}, DAYS[0], end.date(), end)
    cross_live.match_weight_open(book, Tape().openings(DAYS[1], rows), end, end, 10000)
    cross_live.settle(book, Tape().closes(DAYS[1], rows), close, 10000, 100)
    assert cross_live.portfolio_state(book, close) == {k: v for k, v in state.items() if k != "rawCloses"}


def test_portfolio_context_is_opt_in_and_forbids_out_of_pool_entries():
    seen = []
    runtime = SimpleNamespace(exchange=lambda ctx: seen.append(ctx) or {"result": {"600001": .3}})
    PythonStrategy.decide_cross_section(runtime, {"600001": {}}, DAYS[0])
    assert "equity" not in seen[0]
    with pytest.raises(ValueError):
        PythonStrategy.decide_cross_section(runtime, {}, DAYS[0], capital=10000, portfolio=dict(equity=9000))
    assert seen[-1]["equity"] == 9000


def test_out_of_universe_weight_is_reduce_only_even_when_next_open_gaps_down():
    from finscope_market_data.paper.cross_targets import allocations

    book = new_book(10000)
    book.update(positions={"600001": dict(price=20., cost=4000., lots=[["2026-12-01", 200]])}, cash=6000.)
    end = datetime(2026, 12, 2, 15, tzinfo=SHANGHAI)
    target = datetime(2026, 12, 3, 9, 30, tzinfo=SHANGHAI)
    runtime = SimpleNamespace(exchange=lambda ctx: dict(result={"600001": .4}))
    runtime.decide_cross_section = lambda *a, **kw: PythonStrategy.decide_cross_section(runtime, *a, **kw)
    assert cross_live.prepare_orders(book, {}, {}, DAYS[1], target.date(), runtime, 10000, lambda: end, end,
                                     target_aware=True, portfolio_aware=True)
    assert allocations(book, book["crossTargets"], {"600001": 8.})[1] == {"600001": 200}
    runtime.exchange = lambda ctx: dict(result={"600001": .41})
    with pytest.raises(ValueError):
        cross_live.prepare_orders(book, {}, {}, DAYS[1], target.date(), runtime, 10000, lambda: end, end,
                                  target_aware=True, portfolio_aware=True)
    runtime.exchange = lambda ctx: dict(result={})
    assert not cross_live.prepare_orders(book, {}, {}, DAYS[1], target.date(), runtime, 10000, lambda: target, end,
                                         target_aware=True, portfolio_aware=True)
    assert book["crossReduceOnly"] == ["600001"] and book["crossTargets"] == {"600001": .4}


@pytest.mark.parametrize("fresh", [True, False])
def test_ranked_position_after_leaving_screen_cannot_be_increased_or_reopened(fresh):
    from finscope_market_data.paper.cross_targets import allocations

    book = new_book(10000)
    book.update(positions={"600001": dict(price=10., cost=2000., lots=[[DAYS[0], 200]])}, cash=8000.)
    end = datetime(2026, 12, 2, 15, tzinfo=SHANGHAI)
    mark = {"600001": SimpleNamespace(close=10.)} if fresh else {}
    cross_live.settle(book, mark, end, 10000, None)
    seen = []
    runtime = SimpleNamespace(exchange=lambda ctx: seen.append(ctx) or dict(
        result={"ranked": ["600001", "600002"], "slots": 2, "exposure": .9}))
    runtime.decide_cross_section = lambda *a, **kw: PythonStrategy.decide_cross_section(runtime, *a, **kw)
    rows = {"600002": {}}
    raw = {"600002": SimpleNamespace(close=12.)}
    assert cross_live.prepare_orders(book, rows, raw, DAYS[1], datetime.fromisoformat(DAYS[2]).date(),
                                     runtime, 10000, lambda: end, end, target_aware=True, portfolio_aware=True)
    assert seen[-1]["rows"] == rows
    assert seen[-1]["rawCloses"] == ({"600001": 10., "600002": 12.} if fresh else {"600002": 12.})
    assert book["crossTargets"] == {"600001": .2, "600002": .45}
    assert book["crossReduceOnly"] == ["600001"]
    assert allocations(book, book["crossTargets"], {"600001": 4., "600002": 12.})[1]["600001"] == 200
    with pytest.raises(ValueError, match="组合候选排名"):
        cross_live.decide_portfolio(new_book(10000), rows, DAYS[1], runtime, 10000, end, False, raw, None)


def test_revision_routes_control_to_original_main_not_its_internal_control():
    panel = SimpleNamespace(index=dict.fromkeys(DAYS, 100), opening=lambda *_: 10., close=lambda *_: 11.)
    selection = SimpleNamespace(sessions={d: dict(ready=["600001"]) for d in DAYS})
    calls = []

    def decide(rows, day, *, portfolio, capital, control):
        if control:
            return {}
        calls.append(portfolio["equity"])
        return {"600001": .1} if day == DAYS[0] else None

    revised = SimpleNamespace(decide_cross_section=lambda *args, **kwargs: {})
    original = SimpleNamespace(decide_cross_section=decide)
    _, result = cross_managed.run_phase(panel, DAYS, SimpleNamespace(), revised, 10000, selection, Tape(),
                                        dict.fromkeys(DAYS, {"600001": {}}), daily=True, fill=False, baseline=original)
    assert len(calls) == len(DAYS) and calls[1] > 10000
    assert result["strategy"]["fills"] == 0 and result["control"]["fills"] == 1
    assert result["contributions"]["onlyControl"] < 0
    assert result["matchesOriginalControl"] is True

    revised = SimpleNamespace(decide_cross_section=lambda *args, **kwargs: {"600001": .3})
    _, different = cross_managed.run_phase(panel, DAYS, SimpleNamespace(), revised, 10000, selection, Tape(),
                                           dict.fromkeys(DAYS, {"600001": {}}), daily=True, fill=False, baseline=original)
    assert different["matchesOriginalControl"] is False


@pytest.mark.parametrize("with_quality", [False, True])
def test_timing_uses_market_before_screen_and_current_lots_without_altering_original(with_quality):
    from finscope_market_data.paper.cross_timing import TimingProgram

    code = "600001"
    rows = {str(i): {"relative_momentum_20": -.03} for i in range(100)}
    rows[code] = {"relative_momentum_20": .01, "momentum_5": .05, "volatility_20": .025}
    closes = dict(zip(DAYS, (50., 11., 10., 120.)))
    panel = SimpleNamespace(days=DAYS, index=dict.fromkeys(DAYS, 100), opening=lambda *_: 10.,
                            close=lambda day, _: closes[day], members=dict.fromkeys(DAYS, rows),
                            rows=lambda _: rows)
    selection = SimpleNamespace(sessions={d: dict(ready=[code]) for d in DAYS},
                                shortlist=lambda full, day: {code: full[code]}, complete=lambda *_a, **_kw: None)
    market = {}
    for row in rows.values():
        row.update(industry="家电", earnings_yoy=.05)
    quality = {} if with_quality else None
    frames = cross_managed.schedule(panel, DAYS, selection, "DAILY", market=market, quality=quality)
    states = {}

    def decide(frame, day, *, portfolio, capital, control):
        states[day] = portfolio
        return {code: .1} if day == DAYS[0] else None

    def unchanged(frame, day, *, portfolio, capital, control):
        assert "marketClose" not in portfolio and "holdingTiming" not in portfolio
        assert "entryQuality" not in portfolio and "cashChange" not in frame[code]
        return {}

    revised = TimingProgram(SimpleNamespace(decide_cross_section=decide), panel, market, quality=quality)
    baseline = SimpleNamespace(decide_cross_section=unchanged)
    cross_managed.run_phase(panel, DAYS, SimpleNamespace(), revised, 10000, selection, Tape(), frames,
                            daily=True, fill=False, baseline=baseline)
    assert states[DAYS[0]]["marketClose"]["breadth"] == pytest.approx(1 / 101)
    if with_quality:
        assert states[DAYS[0]]["entryQuality"] == {
            code: dict(cashChange=None, peers=100, peerRise=0., peerGrowth=1.)
        }
    else:
        assert "entryQuality" not in states[DAYS[0]]
    assert states[DAYS[0]]["holdingTiming"] == {}
    assert states[DAYS[1]]["holdingTiming"][code]["drawdown"] == 0.
    assert states[DAYS[2]]["holdingTiming"][code]["drawdown"] == pytest.approx(10 / 11 - 1)
    assert states[DAYS[2]]["holdingTiming"][code]["momentum5"] == .05
    assert states[DAYS[2]]["holdingTiming"][code]["volatility20"] == .025
    assert states[DAYS[2]]["marketClose"]["day"] == DAYS[2]
    state = dict(positionDetails={code: dict(stale=True, oldestLotDate=DAYS[1])})
    revised.decide_cross_section(frames[DAYS[2]], DAYS[2], portfolio=state, control=False, capital=10000)
    assert states[DAYS[2]]["holdingTiming"][code] == dict(drawdown=None, momentum5=None, volatility20=None)
    assert "holdingTiming" not in state


def test_lot_drawdown_does_not_bridge_missing_sessions_or_prices():
    from finscope_market_data.paper.cross_timing import lot_drawdown

    closes = dict(zip(DAYS, (20., 12., None, 10.)))
    panel = SimpleNamespace(days=DAYS, close=lambda day, _: closes[day])
    assert lot_drawdown(panel, "600001", DAYS[1], DAYS[-1]) is None
    panel.days = [DAYS[1], DAYS[-1]]
    assert lot_drawdown(panel, "600001", DAYS[1], DAYS[-1]) is None
    assert lot_drawdown(panel, "600001", DAYS[0], DAYS[-1]) is None
