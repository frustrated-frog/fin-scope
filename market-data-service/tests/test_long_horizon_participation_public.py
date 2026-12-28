from copy import deepcopy

import pytest

from finscope_market_data.long_horizon import income_public, participation as rules, participation_archive as store
from finscope_market_data.long_horizon import participation_attribution as attribution
from finscope_market_data.long_horizon import participation_evidence as evidence, participation_public as public
from finscope_market_data.long_horizon import replay


def test_missing_study_optional_and_untrusted_attachment_does_not_block_original(tmp_path):
    current = {"digest": store.PARENT}
    income_public.attach_participation(tmp_path, current)
    assert current == {"digest": store.PARENT}
    directory = store.folder(tmp_path)
    directory.mkdir(parents=True)
    (directory / "summary.json").write_text("{}")
    income_public.attach_participation(tmp_path, current)
    assert current["digest"] == store.PARENT and current["participationError"]
    assert "participation" not in current


def sample():
    values = dict.fromkeys(rules.RULES, .045)
    values.update({"000300": .02, "510300": .03, "510880": .05})
    fees = dict.fromkeys(attribution.EFFECTS, 0.)
    fees.update(tracking=.01, style=.02, holdings=.002, fees=-.005, slippage=-.002)
    return dict(nets=values, effects={k: dict(fees) for k in public.summary.FOCUS})


def test_all_sources_including_fund_legs_must_match_even_when_the_total_gap_is_unchanged():
    period = sample()
    public.sample(period, "510880", {"000300": .02, "ADAPT": .045})
    for mutation in (lambda r: r["nets"].update(ADAPT=.1),
                     lambda r: r["effects"]["BALANCED"].update(style=.03, tracking=0.),
                     lambda r: r["effects"]["ADAPT"].update(cash=.01),
                     lambda r: r["effects"]["ADAPT"].update(fees=.001, slippage=-.008),
                     lambda r: r["effects"]["ADAPT"].pop("receivable"),
                     lambda r: r["effects"].pop("BALANCED")):
        changed = deepcopy(period)
        mutation(changed)
        with pytest.raises(ValueError):
            public.sample(changed, "510880", {"000300": .02, "ADAPT": .045})


def fixture(monkeypatch):
    monkeypatch.setattr(public.spec, "endpoints", lambda *_: list(range(13)))
    dates = ["2013-01-31", *[f"2013-{m:02d}-28" for m in range(2, 13)], "2014-01-31"]
    values = sample()["nets"]
    nav = {k: [(1 + v) ** n for n in range(13)] for k, v in values.items()}
    refs = {k: nav[k][-1]-1 for k in ("000300", "510300", "510880")}
    row = dict(references=refs, start=dates[1], end=dates[-1])
    source = dict(signals=[dict(market60=.15) for _ in range(12)], nav=nav, dates=dates, launches=[row, row])
    nets = {**refs, **dict.fromkeys(rules.RULES, nav["ADAPT"][-1]-1)}
    full = {k: {c: dict(net=nets[k], pending=0, drawdown=-.2) for c in replay.CASES} for k in rules.RULES}
    data = dict(checks={"controls": 10}, trials=[dict(accounts=full), dict(accounts=full)])
    effect = dict.fromkeys(attribution.EFFECTS, 0.)
    effect.update(tracking=nets["510300"] - nets["000300"], style=nets["510880"] - nets["510300"],
                  holdings=nets["ADAPT"] - nets["510880"])
    yearly = dict(nets=nets, effects={k: effect for k in public.summary.FOCUS})
    windows = [dict(start=row["start"], end=row["end"], carry=yearly, cash=yearly)]
    months = [dict(**sample(), market60=.15, start=d, end=d) for d in dates[1:]]
    effects = {k: dict(start=row["start"], end=row["end"], index=nets["000300"], net=nets[k], effects=effect)
               for k in public.summary.FOCUS}
    annual = {k: {m: evidence.annual("past", windows, k, m) for m in public.summary.MODES} for k in rules.RULES}
    tests = {k: dict(mean=.045 - values[k], lower=-.1, upper=.1, adjusted=1.) for k in evidence.peers("past")}
    part = dict(months=months, references=refs, full=full, annual=annual, tests=tests, effects=effects,
                risk={k: dict(pending=0) for k in rules.RULES}, regimes=evidence.regimes(months, "510880"),
                windows=windows, checks=data["checks"])
    part["gates"] = evidence.gates("past", part)
    return source, data, part


def test_reject_stale_timeline_aggregate_controls_and_misreported_decision(monkeypatch):
    source, data, part = fixture(monkeypatch)
    public.validate_part("past", source, data, part)
    for change in (lambda p: p["months"][0].update(market60=-.1),
                   lambda p: p["windows"][0]["carry"]["nets"].update(CUT=.1),
                   lambda p: p["tests"]["BALANCED"].update(mean=.3),
                   lambda p: p["annual"]["ADAPT"]["cash"].update(goals=1),
                   lambda p: p["gates"].update(significant=True),
                   lambda p: p["risk"]["ADAPT"].update(pending=10)):
        bad = deepcopy(part)
        change(bad)
        with pytest.raises(ValueError):
            public.validate_part("past", source, data, bad)
