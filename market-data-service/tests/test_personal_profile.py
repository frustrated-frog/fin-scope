from datetime import datetime
from types import SimpleNamespace

import pytest

from finscope_market_data.paper import cross_live, personal_profile
from finscope_market_data.paper.cross_allocation import RankedTargets
from finscope_market_data.paper.engine import SHANGHAI, new_book
from finscope_market_data.paper.lab import PaperLab
from finscope_market_data.paper.personal_profile import PersonalRuntime, Profile


def test_profile_revision_checks_and_permissions_are_local(tmp_path):
    lab = PaperLab(tmp_path / "personal.db", None)
    profile = Profile()
    assert profile.permits("003816") and profile.permits("601789")
    assert not any(profile.permits(c) for c in ["300093", "301235", "688009", "689009", "920001", "510300", "60x123"])
    with pytest.raises(ValueError):
        Profile(capital=99.009)
    with pytest.raises(ValueError):
        Profile(gem="true")
    changed = Profile(gem=True, capital=20000)
    assert personal_profile.save(lab, 1, changed) == 2
    assert personal_profile.save(lab, 2, changed) == 2
    with pytest.raises(ValueError, match="刷新"):
        personal_profile.save(lab, 1, profile)
    with lab.db() as db:
        assert personal_profile.current(db) == (2, changed)
    assert changed.permits("301235") and not changed.permits("688009")
    assert Profile(star=True).permits("688009") and not profile.permits("301235")


def test_personal_reselection_keeps_market_context_and_private_book_separate():
    end = datetime(2026, 12, 14, 15, tzinfo=SHANGHAI)
    day = str(end.date())
    rows = {c: {"breadth": .52} for c in ("300093", "301235", "600001", "601789")}
    raw = {c: SimpleNamespace(close=30. if c == "600001" else 12.) for c in rows}
    observed = []

    def choose(data, day, **kwargs):
        observed.append((list(data), list(kwargs["portfolio"]["rawCloses"])))
        return RankedTargets(ranked=list(data)[:1], slots=1, exposure=.9)

    full = SimpleNamespace(decide_cross_section=choose)
    personal = PersonalRuntime(full, Profile())

    def decide(runner):
        return cross_live.decide_portfolio(new_book(10000), rows, day, runner, 10000, end, False, raw, None)

    before = decide(full)
    assert decide(personal)[0] == {"601789": .30}
    assert observed[1] == (["601789"], ["601789"])
    assert personal.audit[day]["observed"] == 4 and personal.audit[day]["permitted"] == 2
    assert before == decide(full) and before[0] == {"300093": .9}
    assert observed[0] == observed[2]
    full.decide_cross_section = lambda *a, **kw: {"601789": 1.}
    assert decide(personal) == ({"601789": .3}, {"method": "PERSONAL", "maxWeight": .3})
    full.decide_cross_section = lambda *a, **kw: {"300093": .3}
    with pytest.raises(ValueError, match="未授权"):
        decide(personal)


def test_frozen_profile_rejects_invalid_open_and_retry_even_if_book_is_corrupted():
    book = dict(new_book(10000), personalProfile=Profile().model_dump())
    for retry in (None, {"300093": "BUY"}):
        with pytest.raises(ValueError, match="未授权"):
            cross_live.match_targets(book, {"300093": .2}, {}, None, retry)
    with pytest.raises(ValueError, match="上限"):
        cross_live.match_targets(book, {"600001": .4}, {}, None, None)
    assert book["cash"] == 10000 and book["fills"] == 0
