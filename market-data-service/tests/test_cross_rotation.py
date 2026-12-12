from copy import deepcopy
from types import SimpleNamespace

import pytest

from finscope_market_data.paper import cross_rotation
from finscope_market_data.paper.cross_allocation import RankedTargets
from finscope_market_data.paper.engine import new_book

OLD, NEW = "600001", "600002"


def compare(*, week=.02, prior=.01, bought="2026-11-23", stale=False, price=10., weights=None, **plan):
    book = new_book(10000)
    book.update(cash=5000, positions={OLD: dict(price=10., cost=5000, lots=[[bought, 500]])},
                stale=[OLD] if stale else [])
    frozen = deepcopy(book)
    rank = RankedTargets(**dict(dict(ranked=[NEW, OLD], slots=1, exposure=.5, rankBuffer=2, minimumHold=5), **plan))
    rows = {OLD: dict(momentum_5=prior), NEW: dict(momentum_5=week)}
    raw = {OLD: SimpleNamespace(close=10.), NEW: SimpleNamespace(close=price)}
    signals = []
    targets, _ = cross_rotation.compare(rank, {OLD: .5} if weights is None else weights, {}, book, rows, raw, None,
                                        "2026-12-04", signals)
    assert book == frozen
    return targets, signals


def test_rotation_requires_better_rank_and_positive_five_day_lead_after_costs():
    targets, signals = compare()
    assert targets == {NEW: .5}
    signal, = signals
    assert signal["kind"] == "ROTATE" and (signal["rank"], signal["candidateRank"]) == (2, 1)
    assert signal["hurdle"] == pytest.approx((5 + 5 + 5000 * .0015) / 5000)
    for args in [dict(week=.0135), dict(week=.012), dict(week=-.01, prior=-.04)]:
        targets, signals = compare(**args)
        assert targets == {OLD: .5} and signals[0]["kind"] == "KEEP"


@pytest.mark.parametrize("kwargs", [
    dict(bought="2026-12-02"), dict(stale=True), dict(price=60.), dict(price=0.), dict(week=None),
    dict(prior=float("nan")), dict(ranked=[OLD, NEW]), dict(ranked=[OLD]), dict(expectedReturns={OLD:.01, NEW:.05}),
])
def test_no_rotation_if_locked_stale_insufficient_or_already_priced_by_parent(kwargs):
    assert compare(**kwargs) == ({OLD: .5}, [])


def test_parent_exit_always_wins_over_discretionary_replacement():
    assert compare(weights={}) == ({}, [])
    assert compare(weights={NEW: .5}) == ({NEW: .5}, [])
