from copy import deepcopy

import pytest

from finscope_market_data.long_horizon import desk, income_archive, income_audit, income_protocol as spec
from finscope_market_data.long_horizon import income_public as view, replay
from test_long_horizon_quality_study import prepare


def test_missing_data_is_optional_and_invalid_evidence_never_starts_or_blocks_a_different_study(tmp_path, monkeypatch):
    assert view.public(tmp_path, None) is None
    assert not income_archive.folder(tmp_path).exists()
    prepare(tmp_path, monkeypatch)
    file = tmp_path / "paper.db"
    monkeypatch.setattr(view, "source", lambda *_: None)
    assert "incomeStrength" not in desk.report(file)
    path = income_audit.path(tmp_path)
    path.parent.mkdir(parents=True)
    path.symlink_to(tmp_path / "audit.json")
    with pytest.raises(ValueError, match="链接"):
        view.public(tmp_path, None)
    report = desk.report(file)
    assert "incomeStrength" not in report and report["incomeError"] and report["cashStarts"]
    monkeypatch.setattr(view, "public", lambda *_: {"digest": "income"})
    monkeypatch.setattr(view, "available", lambda *_: True)
    assert desk.report(file)["incomeStrength"]["digest"] == "income"
    assert "incomeStrength" not in desk.report(file, prior=True)
    web = desk.report(file, inline_income=False)
    assert web["incomeDeferred"] and "incomeStrength" not in web
    assert "incomeDeferred" not in desk.report(file, prior=True, inline_income=False)


def fixture():
    accounts = {k: {c: dict(net=.1, pending=0, drawdown=-.12) for c in replay.CASES} for k in spec.RULES}
    rows = [dict(kind="full", signal="2022-01-01", start="2022-01-03", end="2026-12-25", days=100,
                 references={}, accounts=accounts, issues={"counts": {"unresolved": 0}})]
    dates = list(income_audit.CUTOFFS["latest"])
    part = dict(launches=rows, dates=dates, signals=[dict(day=d, scoreDigest="x") for d in dates])
    audit = dict(changes=dict.fromkeys(spec.RULES, 0), review=income_audit.differences(part, part),
                 effects={k: dict(full=dict(net=0, added=.1, omitted=-.1, shared=0)) for k in spec.RULES[1:]},
                 prefixes=[dict(through=d, paths=25, signals=i, digest="ok", codes=500) for i, d in enumerate(dates)])
    return part, audit


def test_all_historical_checks_and_the_sign_of_the_per_security_attribution_are_required():
    part, audit = fixture()
    view.validate_audit("latest", part, part, audit)
    for update in (lambda a: a["prefixes"].pop(), lambda a: a["prefixes"][0].update(paths=24),
                   lambda a: a["prefixes"][1].update(signals=3), lambda a: a["review"].update(changed=1),
                   lambda a: a["effects"]["RAW"]["full"].update(omitted=.1)):
        changed = deepcopy(audit)
        update(changed)
        with pytest.raises(ValueError):
            view.validate_audit("latest", part, part, changed)


def test_mark_sensitivity_must_reproduce_the_base_and_only_discount_the_locked_share():
    part, _ = fixture()
    stats = dict(losses=0, wins={"510300": 1, "512890": 0})
    part["launches"].append(dict(days=12))
    part["summary"] = dict(rolling={k: {"base": stats} for k in spec.RULES})
    stress = {}
    for key in spec.RULES:
        marks = {k: dict(net=n, drawdown=-.12, peak=part["dates"][0], trough=part["dates"][1])
                 for k, n in (("book", .1), ("discount", .078), ("zero", -.01))}
        stress[key] = dict(days=112, rolling=dict(count=1, ending=1, stale=1, book=stats),
                           full=dict(days=100, longDays=0, staleDays=2, endShare=.1, maxShare=.2, scenarios=marks))
    view.validate_liquidity("latest", part, stress)
    for update in (lambda v: v["full"]["scenarios"]["zero"].update(net=.1), lambda v: v.update(days=100),
                   lambda v: v["full"].update(staleDays=120), lambda v: v["rolling"].update(ending=2)):
        changed = deepcopy(stress)
        update(changed["RAW"])
        with pytest.raises(ValueError):
            view.validate_liquidity("latest", part, changed)
