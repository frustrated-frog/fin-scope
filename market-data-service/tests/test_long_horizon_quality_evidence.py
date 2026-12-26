from copy import deepcopy
from types import SimpleNamespace

import pytest

from finscope_market_data.long_horizon import quality_evidence as evidence, replay

KEYS = (*evidence.RULES, "EP_ONLY", "512890")


def record(day, valid, market=0):
    return dict(day=day, eligible=200, matched=valid, reasons={"noReport": 200 - valid},
                latest="2020-10-01", market60=market, sufficient=valid >= 100)


def test_calendar_month_cutoff_prior_state_and_fixed_family(monkeypatch):
    dates = ["2021-12-31", "2022-01-28", "2022-02-28", "2022-03-04"]
    observations = [record(dates[i], 135, r) for i, r in enumerate([.2, -.4, .07])]
    curves = {k: [1., 1., 1., 1.] for k in KEYS}
    curves["REPORT"] = [100., 90., 99., 200.]
    curves["RECENT"] = [100., 120., 135., 180.]
    original = evidence.statistics.paired_tests

    def capture(samples, family):
        assert len(family) == len(samples) == 12
        assert samples["REPORT-NO_CASH"] == pytest.approx([-.1, .1])
        assert samples["RECENT-LAGGED"] == pytest.approx([.2, .125])
        return original(samples, family=family)

    monkeypatch.setattr(evidence.statistics, "paired_tests", capture)
    out = evidence.compare(dates, curves, observations)
    assert out["months"] == 2 and out["states"]["down"]["months"] == 1
    assert out["states"]["up"]["means"]["REPORT"] == pytest.approx(-.1)
    assert out["states"]["down"]["means"]["REPORT"] == pytest.approx(.1)
    assert out["tests"]["REPORT-512890"]["adjusted"] is None
    with pytest.raises(ValueError, match="错位"):
        evidence.compare(dates, curves, observations[1:])


def test_omitted_year_is_the_compound_of_the_remaining_years():
    dates = ["2021-12-31", "2022-12-30", "2023-12-29", "2024-12-31"]
    years = evidence.yearly(dates, {"REPORT": [100., 110., 132., 66.]})
    assert [r["nets"]["REPORT"] for r in years] == pytest.approx([.1, .2, -.5])
    assert [r["omitted"]["REPORT"] for r in years] == pytest.approx([-.4, -.45, .32])


def paired(kind, net):
    book = dict(net=net, drawdown=-.15, pending=0)
    accounts = {key: {case: dict(book) for case in replay.CASES} for key in evidence.RULES}
    row = dict(kind=kind, signal="2021-12-31", start="2022-01-04", end="2022-12-30", days=242)
    control = {case: dict(book, net=.1) for case in replay.CASES}
    return (dict(row, accounts=accounts),
            dict(row, references={"000300": -.1, "512890": .15}, accounts={"EP_ONLY": control}))


def test_observation_gate_ties_fail_and_stress_uses_paired_reference():
    rows, refs = zip(paired("full", .2), paired("holdout", .2), paired("year", .41),
                     paired("year", .2), strict=True)
    years = [dict(omitted=dict(REPORT=.21, EP_ONLY=.18, **{"512890": .17}))]
    coverage = [record("2022-01-28", 100)]
    summary = evidence.summarize(rows, refs, years, coverage)
    assert summary["eligible"]
    base = summary["rolling"]["REPORT"]["base"]
    assert base["wins"] == {"000300": 2, "512890": 2, "EP_ONLY": 2}
    assert base["aboveGoal"] == 1 and base["median"] == pytest.approx(.305)
    rows[2]["accounts"]["REPORT"]["base"]["net"] = .15
    rows[0]["accounts"]["REPORT"]["base"]["drawdown"] = -.16
    rows[3]["accounts"]["REPORT"]["smaller"]["pending"] = 1
    refs[0]["accounts"]["EP_ONLY"]["friction"]["net"] = .25
    years[0]["omitted"]["REPORT"] = .18
    rejected = evidence.summarize(rows, refs, years, [record("2022-01-28", 99)])
    assert not rejected["eligible"]
    assert {k for k, v in rejected["gates"].items() if not v} == {
        "coverage", "accounting", "starts", "friction", "drawdown", "omitted"}
    assert rejected["rolling"]["REPORT"]["smaller"]["pending"] == 1
    refs[1]["signal"] = "2021-11-30"
    with pytest.raises(ValueError, match="日期"):
        evidence.summarize(rows, refs, years, coverage)


def test_coverage_counts_and_composition_are_verified_by_day():
    rows = [record("2021-12-31", 110), record("2022-01-28", 135)]
    summary = evidence.coverage_summary(rows)
    assert summary["minimum"] == .55 and summary["matched"] == 245
    assert summary["reasons"]["noReport"] == 155
    for patch in [dict(latest="2021-12-31"), dict(matched=109), dict(sufficient=False)]:
        with pytest.raises(ValueError):
            evidence.coverage_summary([dict(rows[0], **patch)])
    samples = {i: SimpleNamespace(available={"a", "c"}, audit=r) for i, r in enumerate(rows)}
    choices = [dict(day=row["day"], targets=["a", "b"]) for row in rows]
    paths = {k: dict(selections=deepcopy(choices)) for k in KEYS}
    paths["REPORT"]["selections"][0]["targets"] = ["a", "c"]
    selected = evidence.selections(samples, paths)
    assert selected["REPORT"] == dict(total=4, missing=1, changed=1, changedPeer=1)
    paths["LAGGED"]["selections"].pop()
    with pytest.raises(ValueError, match="错位"):
        evidence.selections(samples, paths)
