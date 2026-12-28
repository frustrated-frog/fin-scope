from copy import deepcopy

import pytest

from finscope_market_data.long_horizon import earnings_evidence as original, earnings_limits as limits
from finscope_market_data.long_horizon import earnings_limits_audit as audit, earnings_limits_public as public
from finscope_market_data.long_horizon import earnings_limits_stats as stats, earnings_public as base
from finscope_market_data.long_horizon import earnings_signals as model, statistics


def row(i):
    return dict(complete=i < 33, start=str(i), end=str(i+1),
                nets={k: (j+1)*i/1000 for j, k in enumerate(limits.RULES)})


def test_nine_monthly_pairs_have_a_common_scope_and_do_not_use_the_stub():
    rows = [row(i) for i in range(34)]
    values = stats.differences(rows)
    assert len(values) == 9 and set(values) == set(limits.PAIRS)
    assert values["D_CAP", "B_CAP"] == pytest.approx([i/1000 for i in range(33)])
    tests = stats.paired(rows)
    stats.validate("middle", rows, tests)
    rows[-1]["nets"]["D_CAP"] = .91
    stats.validate("middle", rows, tests)
    assert all(t["adjusted"] is None for t in tests)
    rows[3]["nets"]["D_CAP"] = .25
    with pytest.raises(ValueError, match="均值"):
        stats.validate("middle", rows, tests)


def test_forty_holm_slots_include_nulls_and_never_change_the_original_twenty_two():
    parent = {name: dict(tests={k: dict(p=None, adjusted=None) for k in original.PEERS}) for name in model.SPANS}
    added = {name: [dict(left=a, right=b, p=.8) for a, b in limits.PAIRS] for name in model.SPANS}
    parent["middle"]["tests"][limits.B].update(p=.0002, adjusted=.0044)
    added["middle"][0]["p"] = .001
    prior = deepcopy((parent, added))
    result = stats.adjust(parent, added)
    assert stats.FAMILY == 40
    assert result["middle"][0]["adjusted"] == pytest.approx(.008)
    assert result["middle"][1]["adjusted"] == pytest.approx(.039)
    assert result["latest"][0]["adjusted"] is None
    assert prior == (parent, added)
    added["middle"].pop()
    with pytest.raises(ValueError, match="重复或缺项"):
        stats.adjust(parent, added)


def test_monthly_compounding_checks_both_untouched_controls_and_all_restricted_paths():
    month = row(1)
    parent = dict(months=[dict(month, nets={**month["nets"], **dict.fromkeys(original.REFS, .04)})])
    full = {k: dict(base=dict(net=v)) for k, v in month["nets"].items()}
    assert stats.monthly(parent, full, [month])[0]["nets"]["000300"] == .04
    full["D_BOTH"]["base"]["net"] = 0.
    with pytest.raises(ValueError, match="全期"):
        stats.monthly(parent, full, [month])
    month["nets"][limits.D] += .01
    with pytest.raises(ValueError, match="未限制"):
        stats.monthly(parent, full, [month])


def test_interaction_is_additive_in_portfolio_returns_only():
    values = [.01, .14, .03, .09, .04, .13, .08, .20]
    full = {k: dict(base=dict(net=v)) for k, v in zip(limits.RULES, values, strict=True)}
    assert stats.interactions(full) == pytest.approx({limits.B: .02, limits.D: .12})


@pytest.mark.parametrize("field,bad", [("rising", 19), ("largest", 4), ("missing", 4), ("size", 21)])
def test_validate_restricted_seats_and_identified_and_unknown_industries(field, bad):
    sample = {k: [dict(size=20, missing=1, largest=3, identified=3, rising=20)] for k in limits.RULES}
    signals = [dict(eligible=500)]
    assert stats.seats(sample, signals)["B_CAP"]["peak"] == 3
    sample["B_BOTH"][0][field] = bad
    with pytest.raises(ValueError, match="席位"):
        stats.seats(sample, signals)


def test_gap_days_are_not_the_number_of_affected_accounts():
    book = dict(curve=[dict(day="2026-10-21", longGaps=1), dict(day="2026-10-22", longGaps=1, stale=1)],
                orders=[])
    metric = dict(pending=3, basisGaps=0)
    result = audit.inspect(book, metric, True)
    assert result["pending"] == result["endStale"] == 1 and result["longGaps"] == 2
    with pytest.raises(ValueError, match="权益标记"):
        audit.inspect(book, dict(metric, pending=2), True)


def test_unavailable_or_bad_appendix_does_not_discard_the_primary_result(tmp_path, monkeypatch):
    monkeypatch.setattr(base, "available", lambda *_: True)
    monkeypatch.setattr(base, "load", lambda *_: ())
    monkeypatch.setattr(base, "primary", lambda *_: dict(digest="original", advance=False))
    monkeypatch.setattr(statistics, "paired_tests", lambda *_: pytest.fail("HTTP must never bootstrap"))
    first = base.read(tmp_path)
    assert first == dict(digest="original", advance=False)
    directory = limits.folder(tmp_path)
    directory.mkdir(parents=True)
    (directory / "summary.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(public, "sources", lambda *_: (_ for _ in ()).throw(ValueError("corrupt")))
    failed = base.read(tmp_path)
    assert failed["limitsError"] and "limitsStudy" not in failed and not failed["advance"]
    monkeypatch.setattr(public, "read", lambda *_: dict(digest="new"))
    assert base.read(tmp_path) == dict(first, limitsStudy=dict(digest="new"))
