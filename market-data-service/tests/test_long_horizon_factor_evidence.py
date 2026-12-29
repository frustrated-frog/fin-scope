import json

import pytest

from finscope_market_data.long_horizon import durable_report as durable, factor_evidence as evidence
from finscope_market_data.long_horizon import participation_archive as store
from finscope_market_data.paper import cross_experiment_archive as sealed


def test_cents_are_reconciled_on_every_day_including_losing_stocks():
    book = dict(capital=250000., curve=[dict(equity=250003.), dict(equity=250005.01)],
                contributions=[{"A": -1., "B": 4.}, {"A": -2., "B": 4.01}])
    assert evidence.attribution(book) == dict(gains=[["B", 8.01]], losses=[["A", -3.]])
    book["curve"][0]["equity"] += .01
    with pytest.raises(ValueError, match="不平"):
        evidence.attribution(book)


def test_rolling_keeps_cash_and_carry_separate_and_accounts_for_suspended_start():
    dates = ["0", "1", "2", "3"]
    main = dict(capital=100, curve=[dict(equity=120, stale=1), dict(equity=110), dict(equity=150)])
    base = dict(capital=100, curve=[dict(equity=100) for _ in range(3)])
    trial = dict(days=2, accounts={"A": dict(base=dict(net=.6, drawdown=0., pending=0)),
                                  evidence.BASE: dict(base=dict(net=.7, drawdown=0., pending=0))})
    args = ([("year", 1, 3)], {"A": {"base": main}, evidence.BASE: {"base": base}},
            [{}, trial], dates, {evidence.INDEX: [100., 100., 95., 100.]})
    rows = evidence.rolling(*args)
    assert rows[0]["start"] == "2" and rows[0]["end"] == "3"
    assert rows[0]["carry"]["A"]["drawdown"] == pytest.approx(110 / 120 - 1)
    carry, cash = (evidence.annual(rows, "A", mode) for mode in ("carry", "cash"))
    assert (carry["goals"], carry["winBase"], carry["flagged"], carry["best"]) == (0, 1, 1, .25)
    assert (cash["goals"], cash["winBase"], cash["flagged"], cash["best"]) == (1, 0, 0, .6)
    trial["days"] = 1
    with pytest.raises(ValueError, match="覆盖"):
        evidence.rolling(*args)


def test_holm_uses_both_periods_keeps_degeneracy_and_rejects_omissions():
    a, b = [dict(p=.01), dict(p=None)], [dict(p=.02), dict(p=.04)]
    parts = dict(middle=dict(tests=a), latest=dict(tests=b))
    evidence.adjust(parts, 4)
    assert [r["adjusted"] for r in a + b] == [.04, None, .06, .08]
    with pytest.raises(ValueError, match="数量"):
        evidence.adjust(parts, 3)


def test_stub_month_is_not_used_for_pairing():
    rows = [dict(complete=i < 2, nets={"A": i, "B": 0.}) for i in range(3)]
    test, = evidence.contrast(rows, [("A", "B")])
    assert test["months"] == 2 and test["p"] is None


def test_one_bad_control_or_missing_test_blocks_entire_study():
    def case(net):
        return {k: dict(net=net, drawdown=-.1) for k in ("base", "friction", "delay")}

    def part():
        return dict(metrics=dict(DURABLE=case(.4), BALANCED=case(.2), NO_BANK=case(.3), BASE_NO_BANK=case(.2)),
                    pending=dict(DURABLE=0), refs={"510300": .1, "512890": .2},
                    tests=[dict(left="DURABLE", right="BALANCED", mean=.02, p=.01)])

    parts = dict(middle=part(), latest=part())
    args = (parts, "DURABLE", 2, durable.nonbank)
    assert evidence.verdict(*args)["passed"]
    middle = parts["middle"]
    middle["metrics"]["NO_BANK"]["base"]["net"] = .2
    assert not evidence.verdict(*args)["passed"] and not middle["gates"]["nonbank"]
    middle["tests"][0].update(p=None, mean=None)
    middle["pending"]["DURABLE"] = 1
    middle["metrics"]["BALANCED"]["delay"]["net"] = .5
    assert not evidence.verdict(*args)["passed"]
    assert {k for k, v in middle["gates"].items() if not v} == {"paired", "nonbank", "delay", "reconciled"}
    middle["tests"][0]["right"] = "other"
    with pytest.raises(ValueError, match="对照"):
        evidence.verdict(*args)


def test_pinned_summary_rejects_rehashed_substitution_and_missing_archive(tmp_path, monkeypatch):
    path = durable.study.folder(tmp_path) / "summary.json"
    assert durable.read(tmp_path) is None
    item = store.finish(path, durable.KEY, dict(passed=False), False)
    monkeypatch.setattr(durable, "SUMMARY", item["digest"])
    assert durable.read(tmp_path)["passed"] is False
    item["result"]["passed"] = True
    path.write_text(json.dumps(item))
    with pytest.raises(ValueError, match="校验摘要"):
        durable.read(tmp_path)
    item.pop("digest")
    path.write_text(json.dumps(dict(item, digest=sealed.digest(item))))
    with pytest.raises(ValueError, match="已核验版本"):
        durable.read(tmp_path)
