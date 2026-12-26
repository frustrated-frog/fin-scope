from collections import Counter
from types import SimpleNamespace

import numpy as np
import pytest

from finscope_market_data.long_horizon import early_accounts as books, early_market, early_prices
from finscope_market_data.long_horizon.execution import Order
from finscope_market_data.long_horizon.ledger import Position
from test_long_horizon_quality_accounts import sample


def test_reference_prices_handle_ex_days_halts_and_split_without_backfilling():
    days = ["2019-01-15", "2019-01-16"]
    raw = {days[0]: 3., days[1]: 3. - .098}
    assert list(early_market.reference("510880", days, raw)) == [3., 3.]
    days = ["2018-12-28", "2021-10-21", "2021-10-22", "2021-10-25", "2021-10-26"]
    raw = {days[1]: 1.639, days[3]: .801, days[4]: .802}
    path = early_market.reference("512890", days, raw)
    assert np.isnan(path[0])
    assert path[1:] == pytest.approx([1.639, 1.639, 1.602, 1.604])
    with pytest.raises(ValueError, match="停牌"):
        early_market.reference("512890", days, {**raw, days[2]: 1.639})
    with pytest.raises(ValueError, match="异常收益"):
        early_market.reference("512890", days, {**raw, days[3]: 1.639})


@pytest.mark.parametrize("buy,opening", [(True, 11.06), (False, 9.05)])
def test_chinext_reform_applies_on_first_trading_day_in_both_directions(buy, opening):
    tape = SimpleNamespace(bars=np.zeros((1, 1), dtype=early_prices.BAR))
    bar = tape.bars[0, 0]
    bar["opening"], bar["previous"] = opening, 10.05
    order = Order("2020-08-20", "300001", 100, buy)
    book = books.EarlyAccount(10000)
    position = Position()
    position.add("2020-08-11", 100, 950.)
    book.positions[order.code] = position
    book._execute("2020-08-21", order, bar, 100000, Counter(), Counter())
    event = book.events[-1]
    assert event["reason"] == "LIMIT" and event["filled"] == 0 and not event["fee"]
    with pytest.raises(ValueError, match="不利价限"):
        books.check_prices(dict(orders=[dict(event, filled=100)]), tape, {"2020-08-21": 0}, {order.code: 0})
    book._execute("2020-08-24", order, bar, 100000, Counter(), Counter())
    assert book.events[-1]["filled"] == 100
    assert books.check_prices(dict(orders=book.events), tape, {"2020-08-24": 0}, {order.code: 0}) == 1


def test_older_missing_rows_carry_only_the_last_mark_until_an_exit_is_visible():
    book = books.EarlyAccount(10000)
    position = Position(quantity=100, mark=8.)
    bar, stats = np.zeros(1, dtype=early_prices.BAR)[0], Counter()
    for _ in range(23):
        assert book._mark("2019-01-02", "600000", position, bar, stats) == 800
    assert not book.events and stats["longGaps"] == 4 and stats["stale"] == 23
    bar["exit"] = True
    assert book._mark("2019-01-03", "600000", position, bar, stats) == 0
    assert book.events[-1]["kind"] == "WRITE_DOWN" and book.events[-1]["loss"] == 800


def test_unchanged_orders_still_reconcile_with_the_older_book_under_all_scenarios():
    tape, frames, columns, start, end = sample()
    _, _, checks = books.launch(tape, frames, columns, start, end, ("REPORT",))
    assert checks["accounts"] == 5 and checks["fills"] == checks["priceChecks"] > 0
