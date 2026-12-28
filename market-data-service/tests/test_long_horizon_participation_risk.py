from copy import deepcopy

import pytest

from finscope_market_data.long_horizon import participation_risk as risk, replay


def test_reset_peak_still_counts_the_first_day_and_the_prior_close():
    book = dict(capital=200, curve=[{"equity": value} for value in (150, 100, 80, 120, 108)])
    full = risk.point(book, 0, 5)
    assert full["drawdown"] == pytest.approx(-.6)
    window = risk.point(book, 2, 5)
    assert window["drawdown"] == pytest.approx(-.2)
    assert window["net"] == pytest.approx(.08)
    assert not window["flagged"]
    with pytest.raises(ValueError, match="起止"):
        risk.point(book, -1, 1)
    book["curve"][2]["equity"] = float("nan")
    with pytest.raises(ValueError, match="净值"):
        risk.point(book, 2, 4)


@pytest.mark.parametrize("index,field,flag", [(0, "stale", 1), (1, "stale", 0), (2, "stale", 1),
                                               (1, "writeDowns", 1), (2, "longGaps", 1), (1, "unresolved", 1),
                                               (0, "unresolved", 0), (1, "basisGaps", 0)])
def test_stale_opening_or_closing_and_same_period_issues_are_identified(index, field, flag):
    book = dict(capital=100., curve=[dict(equity=101.) for _ in range(3)])
    book["curve"][index][field] = 1
    assert risk.point(book, 1, 3)["flagged"] == flag


def fixture(monkeypatch):
    dates = ["2023-12-29", "2024-01-02", "2024-01-03", "2024-01-04"]
    source = dict(dates=dates, nav={"BALANCED": [100., 105., 110., 110.]})
    trials, books = [], {}
    for idx, (a, b) in enumerate([(0, 3), (0, 2), (1, 3)]):
        accounts, paths = {}, {}
        for k in risk.rules.RULES:
            accounts[k], paths[k] = {}, {}
            for case, (capital, _, _) in replay.CASES.items():
                levels = (105, 110, 110) if idx < 2 else (100, 95)
                curve = [dict(day=day, equity=capital * level / 100)
                         for day, level in zip(dates[a+1:b+1], levels)]
                book = dict(capital=capital, curve=curve)
                metrics = risk.point(book, 0, len(curve))
                accounts[k][case] = dict(net=metrics["net"], drawdown=metrics["drawdown"], pending=0)
                paths[k][case] = book
        books[idx] = paths
        trials.append(dict(accounts=accounts, proof=idx))
    monkeypatch.setattr(risk.store, "unpack", lambda _, proof: books[proof])
    monkeypatch.setattr(risk.spec, "windows", lambda *_: [("full", 0, 3), ("year", 0, 2), ("year", 1, 3)])
    study = dict(trials=trials)
    return source, study, risk.part(None, "past", source, study)


def test_cash_and_carry_diverge_after_the_first_window_and_standard_nets_must_agree(tmp_path, monkeypatch):
    source, study, evidence = fixture(monkeypatch)
    monkeypatch.setattr(risk.spec, "SPANS", {"past": ()})
    monkeypatch.setattr(risk.store, "read_file", lambda *_: dict(digest="id", result=dict(past=evidence)))
    current = dict(parts=dict(past=source))
    parent = dict(digest="batch", result=dict(past=study))
    windows = [dict(cash=dict(nets={k: row["accounts"][k]["base"]["net"] for k in risk.rules.RULES}),
                    carry=dict(nets={k: evidence["base"][k]["net"][i] for k in risk.rules.RULES}))
               for i, row in enumerate(study["trials"][1:])]
    parts = dict(past=dict(windows=windows))
    report = risk.public(tmp_path, current, parent, parts)
    row = report["parts"]["past"]["delay"]
    assert row["carry"]["STATIC"]["net"][1] == pytest.approx(110 / 105 - 1)
    assert row["cash"]["STATIC"]["net"][1] == pytest.approx(-.05)
    windows[1]["cash"]["nets"]["CUT"] = .3
    with pytest.raises(ValueError, match="标准情景"):
        risk.public(tmp_path, current, parent, parts)


def test_structurally_invalid_or_wrongly_paired_evidence_cannot_be_displayed(monkeypatch):
    source, study, evidence = fixture(monkeypatch)
    risk.validate("past", source, study, evidence)
    for change in (lambda r: r.pop("smaller"), lambda r: r["larger"].pop("STATIC"),
                   lambda r: r["base"]["ADAPT"]["flagged"].pop(),
                   lambda r: r["delay"]["STATIC"].update(net=[.8, .02]),
                   lambda r: r["base"]["BALANCED"].update(net=[1.1 - 1, .1]),
                   lambda r: r["base"]["STATIC"].update(flagged=[True, 0]),
                   lambda r: r["base"]["CUT"].update(drawdown=[0., -.7])):
        invalid = deepcopy(evidence)
        change(invalid)
        with pytest.raises(ValueError):
            risk.validate("past", source, study, invalid)
    study["trials"][1]["accounts"]["STATIC"]["friction"]["net"] = .9
    with pytest.raises(ValueError, match="未还原"):
        risk.part(None, "past", source, study)
