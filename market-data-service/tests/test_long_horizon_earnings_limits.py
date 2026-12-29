from dataclasses import replace

import numpy as np
import pytest

from finscope_market_data.long_horizon import constrained, earnings_inputs as inputs, earnings_limits as study
from finscope_market_data.long_horizon import earnings_limits_run as run, quality_archive, quality_scores, signals


def sample(size=54):
    rng = np.random.default_rng(314)
    codes = np.array([f"{i:06d}" for i in range(size)])
    prices = np.full(size, 10.)
    frame = signals.Sample(codes, prices, rng.normal(size=(60, size)), np.ones((21, size)), np.ones(size))
    days = ["2021-01-29", "2020-10-30", "2020-07-31"]
    sectors = {c: str(i // 6) for i, c in enumerate(codes) if i >= 6}
    ratios = {d: {c: [10., 1., pe] for c in codes} for d, pe in zip(days, (1., 2., 3.), strict=True)}
    data = inputs.Inputs(days[::-1], ratios, {"2020-06-15": sectors})
    audit = dict(day="2021-02-26", digest="scores", current=dict(dates=days, vintage="2020-06-15"))
    scores = dict(BALANCED=-np.arange(size), DUAL=np.arange(size))
    return quality_scores.Section(frame, dict(zip(codes, prices)), scores, frozenset(), audit), data


def test_fixed_conditions_control_both_rules_and_preserve_scores():
    item, data = sample()
    codes = item.frame.codes
    ratios = data.ratios
    ratios["2021-01-29"][codes[1]][2] = -1
    ratios["2020-10-30"][codes[1]][2] = -.5
    ratios["2021-01-29"][codes[2]][2] = 2.00001
    ratios["2021-01-29"][codes[3]][2] = 4.
    del ratios["2020-07-31"][codes[4]]
    constrained = study.restrict(item, data)
    assert constrained.original is item
    assert len(constrained.rising) == 50
    assert not constrained.rising.intersection(codes[1:5])
    assert len(study.PAIRS) == len(set(study.PAIRS)) == 9
    for key, (original, capped, profitable) in study.POLICY.items():
        picks = constrained.choose(key, set(codes[:12]))
        assert len(picks) == 20
        counts = constrained.describe(picks, key)
        if capped:
            assert counts["largest"] <= 3 and counts["missing"] <= 3
        if profitable:
            assert counts["rising"] == 20
        if not capped and not profitable:
            assert item.choose(original, set(codes[:12])) == picks


def test_buffer_is_computed_after_filtering_and_unknown_is_one_group_without_cash_fill():
    item, data = sample()
    s = study.restrict(item, data)
    codes = list(item.frame.codes)
    eligible = frozenset(codes[10:])
    shifted = replace(s, rising=eligible)
    assert codes[44] not in shifted.choose("BALANCED", {codes[44]})
    assert shifted.choose("B_RISE", {codes[44], codes[4]})[0] == codes[44]
    unknown = replace(shifted, groups=(None,) * len(codes))
    held = set(codes[:13])
    assert unknown.choose("B_BOTH", held) == codes[10:13]
    assert unknown.choose("D_CAP", set()) == codes[:50:-1]
    assert not replace(s, rising=frozenset()).choose("D_RISE", held)
    with pytest.raises(ValueError, match="上限"):
        unknown.describe(codes[:4], "D_CAP")
    with pytest.raises(ValueError, match="盈利条件"):
        shifted.describe(codes[:1], "D_RISE")
    with pytest.raises(ValueError, match="重复"):
        shifted.describe([codes[0], codes[0]], "DUAL")


def test_correlation_rejection_does_not_spend_a_sector_slot():
    item, _ = sample(8)
    frame = item.frame
    frame.returns[:, 1:3] = frame.returns[:, :1]
    groups = ("a", "b", "c", "c", "d", "e", "f", "g")
    chosen = constrained.ranks(frame, item.scores["BALANCED"], {}, group_limit=(groups, 1))
    assert list(chosen[:3]) == ["000000", "000001", "000003"]
    for invalid in ((groups, 0), (groups[:-1], 1), (groups, True)):
        with pytest.raises(ValueError, match="分组"):
            constrained.ranks(frame, item.scores["BALANCED"], {}, group_limit=invalid)


def test_controls_require_both_untouched_groups_with_same_dates_and_selection(tmp_path):
    item, data = sample()
    selected = study.restrict(item, data)
    source = {key: dict(base=dict(selections=[dict(day=item.audit["day"], targets=selected.choose(key, []))]))
              for key in study.ARMS[0]}
    reference = dict(proof=quality_archive.save_in(tmp_path, source, check_only=False),
                     accounts=dict.fromkeys(study.ARMS[0], {}))
    run.controls(tmp_path, reference, reference["accounts"], source)
    assert run.targets(source, {item.audit["day"]: selected}, [item.audit["day"]])["BALANCED"][0]["size"] == 20
    with pytest.raises(ValueError, match="调仓日期"):
        run.targets(source, {}, ["2020-01-31"])
    source["DUAL"]["base"]["selections"][0]["targets"].pop()
    with pytest.raises(ValueError, match="DUAL"):
        run.controls(tmp_path, reference, reference["accounts"], source)
