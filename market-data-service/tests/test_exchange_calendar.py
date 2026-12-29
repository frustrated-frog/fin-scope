import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from finscope_market_data.forecast import calendar_update, trading_calendar
from finscope_market_data.paper import cross_live
from finscope_market_data.paper.engine import new_book
from finscope_market_data.paper.lab import PaperLab
from finscope_market_data.providers import exchange_calendar as provider

RANGES = (
    ("元旦", "01-01", "01-03", "01-05"),
    ("春节", "02-15", "02-23", "02-24"),
    ("清明节", "04-04", "04-06", "04-07"),
    ("劳动节", "05-01", "05-05", "05-06"),
    ("端午节", "06-19", "06-21", "06-22"),
    ("中秋节", "09-25", "09-27", "09-28"),
    ("国庆节", "10-01", "10-07", "10-08"),
)
LAST = date(2026, 12, 31)


def date_text(value):
    day = date.fromisoformat("2026-" + value)
    return f"{day.month}月{day.day}日（星期{'一二三四五六日'[day.weekday()]}）"


def page():
    rows = "".join(
        f"<tr><td>{name}：</td><td>{date_text(first)}至{date_text(last)}休市，{date_text(reopen)}起照常开市。</td></tr>"
        for name, first, last, reopen in RANGES
    )
    return f'<strong>2026年休市安排</strong><br><div><table class="table"><tbody>{rows}</tbody></table></div>'


def payload():
    start = datetime(2026, 1, 1, tzinfo=provider.SHANGHAI)
    items = []
    for n in range(365):
        day = start + timedelta(days=n)
        if day.weekday() < 5 and not any(a <= day.strftime("%m-%d") <= b for _, a, b, _ in RANGES):
            items.append({"date": day.strftime("%Y%m%d"), "date_ms": int(day.timestamp()) * 1000})
    return {"item": items}


@pytest.fixture
def unloaded(monkeypatch):
    monkeypatch.setattr(trading_calendar, "_CLOSURES", {2025: ()})
    trading_calendar.next_session.cache_clear()
    trading_calendar.previous_session.cache_clear()
    yield
    trading_calendar.next_session.cache_clear()
    trading_calendar.previous_session.cache_clear()


def test_each_calendar_day_matches_published_sessions_and_both_gap_endpoints(unloaded):
    first = date(2026, 1, 1)
    days = [first + timedelta(days=i) for i in range(365)]
    sessions = [date.fromisoformat(item["date"]) for item in payload()["item"]]
    expected = set(zip(sessions, sessions[1:]))
    trading_calendar.extend_verified_year(2026, [(a, b) for _, a, b, _ in RANGES])
    for i, day in enumerate(days):
        following = next((d for d in sessions if d > day), None)
        previous = next((d for d in reversed(sessions) if d < day), first - timedelta(days=1))
        assert trading_calendar.next_session(day) == following
        assert trading_calendar.previous_session(day) == previous
        for outcome in days[i:i + 16]:
            assert trading_calendar.consecutive_observed_sessions(day, outcome) == ((day, outcome) in expected)
    assert not trading_calendar.consecutive_observed_sessions(LAST, date(2027, 1, 1))
    assert trading_calendar.consecutive_observed_sessions(date(2024, 5, 17), date(2024, 5, 20))
    assert not trading_calendar.consecutive_observed_sessions(date(2024, 5, 17), date(2024, 5, 21))


async def test_check_both_sources_persist_then_recheck_offline_without_cached_unknown(
    tmp_path, monkeypatch, unloaded
):
    raw = payload()
    api = SimpleNamespace(get_data=AsyncMock(return_value=raw))
    source = SimpleNamespace(get_text=AsyncMock(return_value=page()), aclose=AsyncMock())
    monkeypatch.setattr(provider, "ProviderHttpClient", lambda: source)
    last = date(2025, 12, 31)
    first = date(2026, 1, 5)
    assert trading_calendar.next_session(last) is None
    await calendar_update.refresh(tmp_path, api, last)
    assert len(raw["item"]) == 242
    assert trading_calendar.next_session(last) == first
    assert trading_calendar.previous_session(first) == last
    assert trading_calendar.consecutive_observed_sessions(last, first)
    assert trading_calendar.next_session(date(2026, 9, 30)) == date(2026, 10, 8)
    assert trading_calendar.event_window(first)[6] == first
    assert trading_calendar.next_session(LAST) is None
    assert not trading_calendar.consecutive_observed_sessions(LAST, date(2027, 1, 1))
    path = calendar_update.archive_path(tmp_path, 2026)
    data = json.loads(path.read_bytes())
    assert data["source"] == provider.SSE_URL
    trading_calendar._CLOSURES.pop(2026)
    path.write_text(json.dumps({**data, "sessions": data["sessions"][:-1]}))
    calendar_update.restore(tmp_path)
    assert trading_calendar.verified_through() == 2025
    path.write_text(json.dumps(data))
    calendar_update.restore(tmp_path)
    assert trading_calendar.verified_through() == 2026
    api.get_data.assert_awaited_once()
    source.aclose.assert_awaited_once()


async def test_wait_for_publication_then_reject_conflicting_sessions(tmp_path, monkeypatch, unloaded):
    api = SimpleNamespace(get_data=AsyncMock(return_value={"item": payload()["item"][1:]}))
    source = SimpleNamespace(get_text=AsyncMock(return_value="未公布"), aclose=AsyncMock())
    monkeypatch.setattr(provider, "ProviderHttpClient", lambda: source)
    await calendar_update.refresh(tmp_path, api, date(2025, 12, 20))
    api.get_data.assert_not_awaited()
    source.get_text.return_value = page()
    with pytest.raises(ValueError, match="不一致"):
        await calendar_update.refresh(tmp_path, api, date(2025, 12, 21))
    assert trading_calendar.verified_through() == 2025
    assert not calendar_update.archive_path(tmp_path, 2026).exists()


@pytest.mark.parametrize(
    "old,new",
    [
        ("元旦", "国庆节"),
        ("1月3日（星期六）", "1月3日（星期日）"),
        ("1月5日（星期一）", "1月6日（星期二）"),
        ("10月1日", "13月1日"),
    ],
)
def test_malformed_or_duplicate_holidays_cannot_extend_calendar(old, new):
    rows = provider.schedule_rows(page().replace(old, new), 2026)
    with pytest.raises(ValueError):
        provider.closures(2026, rows)


def test_wrong_clock_or_duplicate_day_rejected():
    first = payload()["item"][0]
    for items in (
        [first, first],
        [{**first, "date_ms": first["date_ms"] + 1}],
        [{**first, "date": "20260106"}],
    ):
        with pytest.raises(ValueError):
            provider.trading_days({"item": items}, 2026)


@pytest.mark.parametrize("package_index,daily_index,source", [
    (None, None, "MISSING"),
    (None, 95, "DAILY_BARS"),
    (95, None, "TDX_OFFICIAL_DAILY_PACKAGE"),
])
def test_last_known_day_settles_once_without_creating_a_fictitious_plan(
        tmp_path, monkeypatch, package_index, daily_index, source):
    def daily(*args):
        assert package_index is None
        if daily_index is None:
            return [SimpleNamespace(trade_date="2026-12-30", is_complete=True, volume=1, close=100)]
        return [SimpleNamespace(trade_date=str(LAST), is_complete=True, volume=1, close=daily_index)]

    store = SimpleNamespace(daily_history_as_of=daily)
    lab = PaperLab(tmp_path / "test.db", None, index_store=store)
    stamp = datetime(2026, 12, 31, 18, 0, tzinfo=provider.SHANGHAI)
    book = new_book(10000)
    book.update(crossIndexBase=100, crossBenchmark=10000)
    book["cash"] = 9000
    book["positions"] = {"600000": {"price": 10, "lots": [["2026-12-30", 100]], "cost": 1000}}
    book["crossTargets"] = {"600000": 0.2}
    book["crossPlan"] = {"day": str(LAST), "targetExecution": True}
    spec = {"rule": {"crossCadence": "DAILY"}, "capital": 10000}
    with lab.db() as db:
        db.execute("INSERT INTO paper_version VALUES(1,'test',?,'{}','test')", (json.dumps(spec),))
        db.execute(
            "INSERT INTO paper_account(id,started,book,status) VALUES(1,'2026-12-30',?,'running')",
            (json.dumps(book),),
        )
    monkeypatch.setattr(
        cross_live.alpha_forward_prices, "equity_session", lambda *_: ({"600000": SimpleNamespace(close=11)}, package_index)
    )
    monkeypatch.setattr(cross_live, "validation_additions", lambda *_: pytest.fail("No signal until verified"))
    for _ in range(2):
        cross_live.evening(lab, cross_live.accounts(lab), stamp)
    row = cross_live.accounts(lab)[0]
    current = json.loads(row["book"])
    assert current["equity"] == 10100 and current["crossMarkDay"] == str(LAST)
    assert current["crossPlan"]["consumed"] and current["crossPlan"]["day"] == str(LAST)
    assert current["lastMissedTargetPlan"]["retried"] is None
    assert "crossPeriod" not in current and row["revision"] == 1 and "日历" in row["status"]
    with lab.db() as db:
        points = [json.loads(r[0]) for r in db.execute("SELECT point FROM paper_point")]
    assert len(points) == 1 and points[0]["events"][0]["action"] == "未成交"
    assert points[0]["benchmark"] == current["crossBenchmark"] == (None if source == "MISSING" else 9500)
    assert points[0]["benchmarkSource"] == source
