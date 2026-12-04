from types import SimpleNamespace

import pytest

from finscope_market_data.paper.cross_execution import replay


def test_replay_executes_only_from_next_raw_open_and_reconciles_lot_fees():
    days = ["2026-12-01", "2026-12-02", "2026-12-03"]
    panel = SimpleNamespace(index=dict.fromkeys(days, 100.))
    sample = dict(curve=[[day, 1., 1.] for day in days],
                  decisions={days[0]: [{"600000": .5}, {"600001": .5}], days[1]: [{}, {}]})
    quote = SimpleNamespace(open=10., close=11., low=9.9, high=11.1, volume=10000)

    class Tape:
        def closes(self, day, codes):
            return {c: SimpleNamespace(close=10.) for c in codes}

        def openings(self, day, codes):
            return {c: quote for c in codes if c == "600000"}

        def actions(self, code, day):
            return []

    row = replay(panel, sample, Tape(), 10000)
    [buy, sell] = row["orders"]
    assert buy["side"] == "BUY" and buy["quantity"] == 400 and buy["fee"] == 5
    assert buy["at"].startswith(days[1] + "T09:35")
    assert sell["side"] == "SELL" and sell["fee"] > 5
    assert sell["at"].startswith(days[2] + "T09:35")
    assert row["strategy"]["net"] < 0
    assert row["control"]["net"] is None
    assert row["control"]["requested"] == 1 and row["control"]["observedOpening"] == 0
    assert row["strategy"]["averageTargetHeld"] == pytest.approx(.5)


def test_replay_separates_missing_prices_from_observed_cash():
    days = ["2026-12-01", "2026-12-02"]
    panel = SimpleNamespace(index=dict.fromkeys(days, 100.))
    sample = dict(curve=[[day, 1., 1.] for day in days], decisions={days[0]: [{"600000": .5}, {}]})
    tape = SimpleNamespace(closes=lambda *_: {}, openings=lambda *_: {}, actions=lambda *_: None)
    result = replay(panel, sample, tape, 10000)
    assert result["strategy"]["net"] is None
    assert result["strategy"]["missingRaw"] == 1
    assert result["control"]["net"] == 0


def test_official_close_fills_only_the_price_used_for_planning(tmp_path, monkeypatch):
    from finscope_market_data.paper import cross_execution

    day = "2026-12-01"
    tape = cross_execution.ArchivedTape(tmp_path, day, day)
    tape.warm({"600000": [day]})
    official = SimpleNamespace(symbol=SimpleNamespace(code="600000", market=SimpleNamespace(value="SH")),
                               close=22., amount=2_000., volume=100)
    monkeypatch.setattr(cross_execution, "TdxDailyPackageService",
                        lambda *args, **kwargs: SimpleNamespace(fetch=lambda _: [official]))
    assert tape.warm_closes({"600000": [day]}, {day}) == 1
    assert tape.closes(day, ("600000",))["600000"].close == 22.
    assert not tape.openings(day, ("600000",))
