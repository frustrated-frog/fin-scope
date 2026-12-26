from copy import deepcopy

import pytest

from finscope_market_data.long_horizon import early_archive, early_evidence as stats, early_protocol as spec
from finscope_market_data.long_horizon import quality_evidence, replay


def test_two_horizons_have_distinct_openings_and_945_independent_accounts():
    count = 0
    for key, opening, periods in (("value", "2018-02-01", 36), ("quality", "2019-04-01", 22)):
        dates = stats.dates_for(key)
        starts = stats.starts(dates)
        assert dates[1] == opening and dates[-1] == "2021-12-31"
        assert len(starts) == periods + 1 and starts[0] == ("full", 0, len(dates) - 1)
        assert starts[1][1] == 0 and starts[-1][2] == len(dates)-1
        assert ("512890" in stats.references(key)) == (key == "quality")
        for _, a, b in starts[1:]:
            assert len({d[:7] for d in dates[a + 1:b + 1]}) == 12
            assert dates[a][:7] != dates[a + 1][:7]
            assert b == len(dates)-1 or dates[b][:7] != dates[b + 1][:7]
        count += len(starts) * len(spec.RULES[key]) * len(replay.CASES)
    assert count == 945


def test_holm_preserves_family_size_across_two_calendar_spans_and_degenerate_differences():
    parts = {}
    ps = iter([.002, .003, .004, None, .01, .02, .03, .15, .32])
    for name, pairs in spec.TESTS.items():
        n = 47 if name == "value" else 33
        tests = {f"{a}-{b}": dict(p=next(ps), adjusted=.5, months=n, block=3, iterations=10000) for a, b in pairs}
        parts[name] = dict(comparison=dict(months=n, tests=tests))
    stats.correct(parts)
    values = [t["adjusted"] for part in parts.values() for t in part["comparison"]["tests"].values()]
    assert values[3] is None
    assert values[:3] == pytest.approx([.018, .024, .028])
    assert values[4:] == pytest.approx([.06, .10, .12, .45, .64])
    tests.pop("LOCK-EP_ONLY")
    with pytest.raises(ValueError, match="九项"):
        stats.correct(parts)


def reference_case():
    dates = stats.dates_for("value")
    nav = {code: [250000.] * len(dates) for code in (*stats.references("value"), *spec.VALUE_RULES)}
    rows = []
    for kind, a, b in stats.starts(dates):
        accounts = {rule: {case: dict(net=0., pending=0, drawdown=0.) for case in replay.CASES}
                    for rule in spec.VALUE_RULES}
        rows.append(dict(kind=kind, signal=dates[a], start=dates[a + 1], end=dates[b], days=b-a, accounts=accounts,
                         references={k: 0. for k in stats.references("value")}))
    return dict(dates=dates, nav=nav, launches=rows, comparison=dict(months=47), years=quality_evidence.yearly(dates, nav),
                summary=stats.summary("value", rows))


def test_missing_window_dates_prices_or_shifted_annual_rates_rejected(tmp_path):
    assert early_archive.read(tmp_path) is None
    original = reference_case()
    stats.confirm("value", original)
    assert original["summary"]["rolling"]["L4"]["base"]["wins"]["EP_ONLY"] == 0
    for change in (lambda r: r["launches"].pop(),
                   lambda r: r["launches"][2].update(signal="2018-01-31"),
                   lambda r: r["nav"]["EP_ONLY"].__setitem__(-1, 249999),
                   lambda r: r["nav"]["510300"].__setitem__(-1, 249999),
                   lambda r: r["summary"].update(count=1),
                   lambda r: r["years"][1]["nets"].update(EP_ONLY=.01)):
        changed = deepcopy(original)
        change(changed)
        with pytest.raises(ValueError):
            stats.confirm("value", changed)
    path = tmp_path / "file.json"
    path.write_text("source")
    alias = tmp_path / "alias"
    alias.symlink_to(path)
    with pytest.raises(ValueError, match="资料"):
        early_archive.fingerprint(alias, 8)
