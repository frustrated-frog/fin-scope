from datetime import date, timedelta

import pytest

from finscope_market_data.long_horizon import income_protocol as protocol, income_sources as sources, replay


def test_raw_benchmarks_must_match_the_full_historical_calendar_or_fund_start():
    dates = ["2010-01-04", "2013-01-31", "2013-02-01"]
    values = dict.fromkeys(dates[1:], 2.)
    sources.validate("reference", "510300", values, dates)
    with pytest.raises(ValueError, match="交易日"):
        sources.validate("reference", "000300", values, dates)
    with pytest.raises(ValueError, match="交易日"):
        sources.validate("reference", "510300", dict.fromkeys(dates, 2.), dates)


def test_actions_never_leak_between_years_and_cannot_repeat_a_company_period():
    day = "2013-02-01"
    rows = [dict(code=str(c), ex=day, period="2012-12-31", cash=.1, shares=0) for c in range(1000)]
    sources.validate("actions", "2013", rows, [day])
    with pytest.raises(ValueError, match="重复"):
        sources.validate("actions", "2013", [*rows, rows[0]], [day])
    with pytest.raises(ValueError, match="金额"):
        sources.validate("actions", "2014", rows, [day])


def test_three_periods_have_no_common_pnl_and_the_last_partial_month_is_excluded():
    count = tests = 0
    last = None
    for name, (start, end, _, months) in protocol.SPANS.items():
        if last:
            assert last == start
        last = end
        d = date.fromisoformat(start)
        dates = []
        while str(d) <= end:
            if d.weekday() < 5:
                dates.append(str(d))
            d += timedelta(days=1)
        windows = protocol.windows(name, dates)
        assert windows[0] == ("full", 0, len(dates) - 1)
        assert len(windows) == months - 10
        if name == "latest":
            assert dates[windows[-1][-1]][:7] == "2026-11"
        else:
            assert windows[-1][-1] == len(dates) - 1
        count += len(windows) * len(replay.CASES) * len(protocol.RULES)
        tests += len(protocol.pairs(name))
    assert count == protocol.COUNT == 3400 and tests == 18
