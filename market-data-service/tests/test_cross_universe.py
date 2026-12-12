from datetime import datetime
from types import SimpleNamespace

from finscope_market_data.overnight.models import MinuteBar
from finscope_market_data.paper import cross_universe, cross_screen


def rule(count):
    return cross_universe.UniverseScreen(rankBy="pb", descending=False, count=count,
                                        filters=[dict(field="roe", minimum=0, maximum=None)])


def test_daily_selects_all_eligible_without_minute_reads_or_legacy_cap(tmp_path, monkeypatch):
    def unexpected(*_):
        raise AssertionError("日线路径不应读取分钟资料")
    monkeypatch.setattr(cross_universe, "minute_rows", unexpected)
    selection = cross_universe.DatedSelection(tmp_path, rule(60), "MARKET_DAILY")
    rows = {str(i).zfill(6): dict(pb=1, roe=0) for i in reversed(range(80))}
    rows["000000"]["pb"] = None
    rows["000001"]["roe"] = -1
    selected = selection.apply(rows, "2026-12-01")
    assert len(selected) == 60
    assert list(selected)[:2] == ["000002", "000003"]
    assert selection.sessions["2026-12-01"]["universe"] == 80


def test_minutes_read_only_frozen_candidates_and_never_fill_from_outside(tmp_path, monkeypatch):
    reads = []
    def minute_rows(_, day, codes):
        reads.append((day, codes))
        return {"B": {"minute_return_30": .02}} if "B" in codes else {}
    monkeypatch.setattr(cross_universe, "minute_rows", minute_rows)
    selector = cross_universe.DatedSelection(tmp_path, rule(2), "MARKET_MINUTE")
    def rows(day):
        return {c: dict(roe=1, pb=v) for c, v in zip("ABC", {"2026-12-01": (1, 2, 3),
            "2026-12-02": (1, 3, 2), "2026-12-03": (None, None, None)}[day])}
    days = ["2026-12-01", "2026-12-02", "2026-12-03"]
    panel = SimpleNamespace(rows=rows, index=dict.fromkeys(days, 1), close=lambda *_: 10, opening=lambda *_: 10)
    def decide(sample, day, **_):
        assert day == days[0] and list(sample) == ["B"] and sample["B"]["minute_return_30"] == .02
        return {"B": .5}
    result = cross_screen.sample(panel, days, SimpleNamespace(cadence="DAILY"), SimpleNamespace(decide_cross_section=decide),
                                 10000, aligned=True, selection=selector)
    assert [codes for _, codes in reads] == [["A", "B"], ["A", "C"], []]
    assert result["decisions"] == {days[0]: [{"B": .5}, {"B": .5}], days[2]: [{}, {}]}
    assert selector.sessions[days[1]]["ready"] == []


def test_minute_window_requires_the_full_clock_and_only_uses_last_six_amounts():
    bars = [MinuteBar(ended_at=datetime.fromisoformat("2026-12-01T" + t), open=10, high=11, low=9,
                      close=10, amount=1) for t in cross_universe.CLOCKS]
    bars[-1].close = 11
    from pytest import approx
    values = cross_universe.minute_features(bars)
    assert values.pop("minute_closes") == [10] * 47 + [11]
    assert values.pop("minute_amounts") == [1] * 48
    assert values == approx(dict(minute_return_30=.1, minute_amount_share_30=.125,
                                                               minute_close_location=1))
    assert cross_universe.minute_features(bars[1:]) is None
    assert cross_universe.minute_features([bars[1], *bars[1:]]) is None


def day_bars(day, price=10.):
    return [MinuteBar(ended_at=datetime.fromisoformat(day + "T" + clock), open=price, high=price, low=price,
                      close=price, amount=100, volume=10) for clock in cross_universe.CLOCKS]


def test_prefetch_is_after_shortlist_scoped_grouped_and_cached(tmp_path, monkeypatch):
    from finscope_market_data.overnight.store import OvernightStore
    from finscope_market_data.paper import cross_minutes, cross_managed

    days = ["2026-01-05", "2026-01-06"]
    store = OvernightStore(tmp_path / "overnight-research.db")
    store.save_bars("600000.SH", day_bars(days[0]) + day_bars(days[1]))
    calls = []

    def fetch(provider, code, through, *, start):
        calls.append((code, str(start), through.isoformat()))
        return day_bars(days[0]) + day_bars(days[1]) + day_bars("2026-01-07")

    monkeypatch.setattr(cross_minutes.BaostockMinuteHistoryProvider, "fetch", fetch)
    rows = {c: dict(pb=i, roe=1) for i, c in enumerate(["600000", "000002", "600003"])}
    panel = SimpleNamespace(rows=lambda d: rows)
    for _ in range(2):
        selection = cross_universe.DatedSelection(tmp_path, rule(2), "MARKET_MINUTE")
        result = cross_managed.schedule(panel, days, selection, "DAILY", fill=True)
        assert list(result[days[0]]) == ["600000", "000002"]
        assert len(result[days[1]]["000002"]["minute_amounts"]) == 48
        assert selection.sessions[days[1]]["supplemented"] == 1
    assert calls == [("000002.SZ", days[0], days[1] + "T15:00:00")]
    assert "minute_amounts" not in rows["600000"]
    assert not cross_universe.minute_rows(tmp_path, days[0], ["000002"])


def test_incomplete_conflicting_and_failed_minutes_never_mix_or_fabricate(tmp_path, monkeypatch):
    from finscope_market_data.overnight.store import OvernightStore
    from finscope_market_data.paper import cross_minutes

    day = "2026-01-05"
    store = OvernightStore(tmp_path / "overnight-research.db")
    store.save_bars("600000.SH", day_bars(day)[:2])
    store.save_bars("600003.SH", day_bars(day))

    def fetch(provider, code, through, *, start):
        if code == "600000.SH":
            return day_bars(day, 15.)
        if code == "000002.SZ":
            return day_bars(day)[:-1]
        raise cross_minutes.ProviderError("TIMEOUT", "超时")

    monkeypatch.setattr(cross_minutes.BaostockMinuteHistoryProvider, "fetch", fetch)
    selection = cross_universe.DatedSelection(tmp_path, rule(4), "MARKET_MINUTE")
    rows = {c: dict(pb=i, roe=1) for i, c in enumerate(["600000", "000002", "600003", "600004"])}
    result = selection.apply(rows, day, fill=True)
    assert list(result) == ["600003"]
    assert selection.sessions[day]["minuteGaps"] == {"INCOMPLETE_SESSION": 1, "PRICE_CONFLICT": 1, "TIMEOUT": 1}


def test_signed_composite_uses_common_sample_and_code_tie_break(tmp_path):
    import pytest
    config = dict(rankBy="cap", filters=[], count=3, descending=True,
                  factors=[dict(field="roe", weight=2), dict(field="pb", weight=-1)])
    selection = cross_universe.DatedSelection(tmp_path, cross_universe.UniverseScreen(**config), "MARKET_DAILY")
    frame = selection.apply({"B": dict(roe=3, pb=1), "A": dict(roe=3, pb=1), "C": dict(roe=1, pb=5),
                             "D": dict(roe=1000, pb=None)}, "2026-01-05")
    assert list(frame) == ["A", "B", "C"]
    assert frame["A"]["screen_score"] == pytest.approx(2**-.5)
    assert frame["C"]["screen_score"] == pytest.approx(-2**.5)
    for factors in [[dict(field="roe", weight=0)], config["factors"] * 2]:
        with pytest.raises(ValueError):
            cross_universe.UniverseScreen(**{**config, "factors": factors})


def test_industry_selection_uses_peers_and_excludes_missing_or_constant_groups():
    from finscope_market_data.paper.cross_protocol import AuthoredProgram

    rows = {c: dict(industry=group, roe=r) for group, codes, values in [
        ("甲", "ABC", [10, 11, 12]), ("乙", "DEF", [1, 2, 3]), ("丙", "GH", [1, 2]),
        (None, "IJK", [1, 2, 3]), ("丁", "LMN", [4, 4, 4])
    ] for c, r in zip(codes, values)}
    screen = cross_universe.UniverseScreen(rankBy="roe", count=6, descending=True, filters=[], industryRelative=True)
    assert screen.select(rows) == list("CFBEAD")
    schema = AuthoredProgram.model_json_schema()["$defs"]["AuthoredScreen"]
    assert set(schema["required"]) == schema["properties"].keys()
