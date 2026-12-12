from datetime import date
import json
from types import SimpleNamespace

import pytest

from finscope_market_data.paper.cross_execution import complete_cash_date, replay
from finscope_market_data.providers import baostock_actions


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


def test_dividend_and_bonus_post_independently_on_both_legs_and_repeated_replays():
    from finscope_market_data.paper.cross_execution import losses
    from finscope_market_data.paper.engine import new_book
    from finscope_market_data.paper.research_rights import apply, unresolved

    event = dict(ex_date="2026-11-10", pay_date="2026-11-12", listing_date="2026-11-13",
                 dividend_per_share=.125, per_share_bonus=.29)
    tape = SimpleNamespace(actions=lambda *_: [event])
    for _ in range(3):
        book = new_book(0)
        book["positions"]["600000"] = dict(lots=[["2026-11-09", 100], ["2026-11-10", 100]], price=10, cost=2000)
        losses(book, "2026-11-10", tape)
        losses(book, "2026-11-10", tape)
        assert book["cash"] == 0 and book["dividendReceivable"] == 12.5
        assert book["positions"]["600000"]["lots"][-1] == ["9999-12-31", 29]
        apply(book, "2026-11-13")
        apply(book, "2026-11-13")
        assert book["cash"] == book["realized"] == 12.5
        assert book["dividendReceivable"] == 0 and not unresolved(book)
        assert book["positions"]["600000"]["lots"][-1] == ["2026-11-12", 29]
        assert "recognized" not in event and "released" not in event and "paid" not in event


def test_unresolved_or_conflicting_terms_never_create_spendable_cash(tmp_path):
    from finscope_market_data.paper.cross_execution import ArchivedTape, losses
    from finscope_market_data.paper.engine import new_book
    from finscope_market_data.paper.research_rights import unresolved

    day = "2026-11-10"
    tape = ArchivedTape(tmp_path, day, day)
    tape.rights["600000"] = [(day, day, [], set()), (day, day, None, {day})]
    assert tape.actions("600000", day) is None
    event = dict(ex_date=day, dividend_per_share=.2, per_share_bonus=0.)
    for events in ([event], [dict(event, currency="USD")], [dict(event, dividend_per_share=-1.)],
                   [dict(event, termsKnown=False)], [event, dict(event, dividend_per_share=.3)],
                   [dict(event, pay_date="2026-11-09")], [dict(event, allotment_ratio=.1)]):
        book = new_book(0)
        book["positions"]["600000"] = dict(lots=[["2026-11-09", 100]], price=10, cost=1000)
        tape.rights["600000"] = [(day, day, events, set())]
        losses(book, day, tape)
        assert book["cash"] == 0 and unresolved(book) == [day + "/600000"]
        assert book.get("dividendReceivable", 0) == (20 if events == [event] or "allotment_ratio" in events[0] else 0)


def test_verify_star_board_actions_with_market_validation(monkeypatch):
    raw = json.dumps(dict(fields=list(baostock_actions.FIELDS), rows=[]))
    monkeypatch.setattr(baostock_actions.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=0, stdout=raw))
    provider = baostock_actions.BaostockActionProvider()
    dates = (date(2026, 1, 5), date(2026, 12, 11))
    assert provider.fetch("688387.SH", *dates)["status"] == "COVERED"
    with pytest.raises(ValueError):
        provider.fetch("688387.SZ", *dates)


def test_only_fill_matching_cash_payment_date_without_conflicts():
    ex = "2026-06-17"
    cash = dict(ex_date=ex, dividend_per_share=.033, per_share_bonus=0.)
    verified = dict(cash, pay_date="2026-06-19")
    for details in ([dict(verified, dividend_per_share=.04)], [dict(verified, per_share_bonus=.1)],
                    [verified, dict(verified, pay_date=ex)], [cash], [dict(verified, currency="USD")]):
        primary = dict(cash)
        complete_cash_date([(ex, ex, [primary], set())], ex, details)
        assert "pay_date" not in primary
    complete_cash_date([(ex, ex, [cash], set())], ex, [verified, verified])
    assert cash["pay_date"] == "2026-06-19"
