from copy import deepcopy

import pytest

from finscope_market_data.long_horizon import income_protocol as spec, participation as rules
from finscope_market_data.long_horizon import participation_evidence as evidence, participation_summary


def month(i, prior, index, original, candidate):
    nets = dict.fromkeys(rules.RULES, original)
    nets.update(ADAPT=candidate, UP_BETA=original + .01, CUT=original - .01)
    nets.update({"000300": index, "510300": index, "510880": original})
    return dict(start=f"2020-0{i}-01", end=f"2020-0{i}-28", market60=prior, nets=nets)


def test_prior_and_realized_market_states_are_distinct_and_boundary_returns_are_explicit():
    rows = [month(1, .0, -.15, -.03, -.07), month(2, -.02, .23, .11, .06), month(3, -.1, .0, -.02, -.01)]
    grouped = evidence.regimes(rows, "510880")
    assert grouped["strongUp"]["means"] == {} and grouped["strongUp"]["interaction"] is None
    assert grouped["up"]["lagWithStyle"] == 1
    assert grouped["weakUp"]["interaction"] == pytest.approx(-.05)
    assert grouped["strongDown"]["count"] == grouped["weakDown"]["count"] == 1
    assert grouped["down"]["wins"]["BALANCED"] == 1
    linked = evidence.linked(rows)
    assert linked["effects"] == pytest.approx(dict(strongUp=0, strongDown=-.04 * 1.11 * .98,
                                                  weakUp=-.05 * .93 * .98, weakDown=.01 * .93 * 1.06))
    assert linked["candidate"] == pytest.approx(.93 * 1.06 * .99 - 1)
    assert linked["original"] == pytest.approx(.97 * 1.11 * .98 - 1)
    rows[0]["nets"]["BALANCED"] = -1
    with pytest.raises(ValueError, match="正净值"):
        evidence.linked(rows)


def test_realized_betas_and_monthly_tests_both_exclude_incomplete_last_month(monkeypatch):
    days = ["2025-12-31", "2026-01-05", "2026-01-30", "2026-02-02", "2026-02-27", "2026-03-02"]
    points = [0, 2, 4]
    monkeypatch.setattr(spec, "endpoints", lambda name, dates: points)
    signals = [dict(day=days[i], market60=(.1 if not i else -.1)) for i in (0, 2, 4)]
    source = dict(dates=days, signals=signals)
    nav = {k: [100., 98., 101., 105., 113., 1.] for k in (*rules.RULES, "000300", "510300", "512890")}
    periods = evidence.monthly("latest", source, nav)
    assert len(periods) == 2 and periods[-1]["end"] == days[4]
    assert periods[1]["nets"]["ADAPT"] == pytest.approx(113 / 101 - 1)
    beta = participation_summary.exposure(nav, points, signals)
    assert beta["weak"]["days"] == 2 and beta["strong"]["beta"]["ADAPT"] == pytest.approx(1.)
    signals[0]["day"] = days[1]
    with pytest.raises(ValueError, match="错位"):
        evidence.monthly("latest", source, nav)


def test_joint_holm_keeps_all_21_positions_even_when_a_control_is_constant():
    parts = {name: dict(tests={key: dict(p=1., iterations=10000, block=3, months=months)
                               for key in evidence.peers(name)})
             for name, (_, _, _, months) in spec.SPANS.items()}
    parts["latest"]["tests"]["STATIC"]["p"] = None
    parts["past"]["tests"]["BALANCED"]["p"] = .001
    adjusted = evidence.adjust(parts)
    assert len(adjusted) == 21 and adjusted["latest", "STATIC"] is None
    assert adjusted["past", "BALANCED"] == pytest.approx(.021)
    parts["middle"]["tests"].pop("510300")
    with pytest.raises(ValueError, match="七个"):
        evidence.adjust(parts)


def test_lead_must_survive_drawdown_costs_incomplete_data_and_absolute_return_checks():
    controls = {k: dict(net=.1, drawdown=-.2) for k in ("base", "friction", "delay")}
    candidate = {k: dict(net=.2, drawdown=-.15) for k in controls}
    months = [month(1, .0, -.15, -.03, -.03), month(2, -.02, .23, .11, .12)]
    annual = [{"cash": month(1, .01, .08, .1, x)} for x in (-.1, .2, .59)]
    year = evidence.annual("past", annual, "ADAPT", "cash")
    assert year["losses"] == 1 and year["goals"] == 1
    report = dict(regimes=evidence.regimes(months, "510880"), full=dict(BALANCED=controls, ADAPT=candidate),
                  references={"510300": .12, "510880": .18}, annual=dict(ADAPT=dict(cash=year)),
                  risk=dict(ADAPT=dict(pending=0)), tests=dict(BALANCED=dict(adjusted=.04, mean=.001)))
    assert all(evidence.gates("past", report).values())
    for key, mutate in [
        ("delay", lambda r: r["full"]["ADAPT"]["delay"].update(net=.17)),
        ("data", lambda r: r["risk"]["ADAPT"].update(pending=1)),
        ("drawdown", lambda r: r["full"]["ADAPT"]["base"].update(drawdown=-.20)),
        ("down", lambda r: r["regimes"]["down"]["means"].update(ADAPT=-.031)),
        ("significant", lambda r: r["tests"]["BALANCED"].update(adjusted=None)),
        ("majority", lambda r: r["annual"]["ADAPT"]["cash"]["wins"].update(BALANCED=1)),
    ]:
        changed = deepcopy(report)
        mutate(changed)
        assert not evidence.gates("past", changed)[key]
