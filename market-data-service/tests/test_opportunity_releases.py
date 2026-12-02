from datetime import datetime
from types import SimpleNamespace as NS
import pytest
from finscope_market_data.paper.releases import manifest, entry_v2
from finscope_market_data.paper.opportunity_study import outcome, condition_entries


def test_release_digest_and_entry_after_signal():
    assert len(manifest.verify()) == 64
    early = dict(open=10, close=10.1, high=10.2, low=10)
    late = dict(open=10.2, close=10.3, high=10.4, low=10.1)
    nextbar = dict(open=10.35, close=10.4, high=10.5, low=10.3)
    rows = list(
        zip(
            ["2026-11-01T09:" + s + ":00" for s in ("35", "40", "45")],
            [early, late, nextbar],
        )
    )
    assert condition_entries(rows, NS(open=10), 10)["confirmation"] == 10.35
    assert "confirmation" not in condition_entries(rows[::2], NS(open=10), 10)
    assert not entry_v2.entry("event", 10, rows, rows[-1][0], rows[1][0])
    assert entry_v2.exit_reason("A06", 1, 0.05) and not entry_v2.exit_reason(
        "A07", 1, 0.05
    )


def test_open_labels_have_maturity_and_additive_components():
    p = NS(
        days=["a", "b", "c"],
        prices={
            d: {"x": NS(open=op, close=cl)}
            for d, op, cl in [("a", 10, 11), ("b", 12, 11), ("c", 13, 12)]
        },
    )
    r = outcome(p, 0, "x", 10, 2)
    assert r["mature"] == "c" and r["gross"] == pytest.approx(
        r["overnight"] + r["intraday"]
    )
    assert r["net"] < r["gross"] and outcome(p, 1, "x", 10, 2) is None
