from dataclasses import replace

import numpy as np
import pytest

from finscope_market_data.long_horizon import (
    archive, cash_notices, desk, protocol, replay, results, sensitivity, signals, statistics,
)
from test_long_horizon_verify import quotes


def test_replace_total_from_public_notice_without_mutating_original_or_double_credit():
    tape = quotes()
    day = protocol.FIRST_SIGNAL
    i = tape.days.index(day)
    ex, code = tape.days[i + 1], tape.codes[0]
    tape.bars[i, 0]["close"] = 45.65
    tape.bars[i + 1, 0]["previous"] = 44.26
    old = dict(cash=.4, record=day, shares=0.)
    tape.actions[ex, code] = [old]
    notice = replace(cash_notices.NOTICES[3], code=code, notice=day, record=day, ex=ex)
    revised = cash_notices.corrected(tape, [notice])
    assert revised.actions[ex, code][0]["cash"] == 1.4
    assert tape.actions[ex, code] == [old] and "cashNotices" not in tape.sources
    assert len(revised.sources["cashNotices"]) == 1
    with pytest.raises(ValueError, match="不可叠加"):
        cash_notices.corrected(tape, [replace(notice, original=None)])
    with pytest.raises(ValueError, match="日期"):
        cash_notices.corrected(tape, [replace(notice, record=tape.days[i - 1])])
    with pytest.raises(ValueError, match="原版本"):
        cash_notices.corrected(tape, [replace(notice, original=.7)])
    with pytest.raises(ValueError, match="除息参考"):
        cash_notices.corrected(tape, [replace(notice, reference=1.2)])
    with pytest.raises(ValueError, match="唯一性"):
        cash_notices.corrected(tape, [notice, notice])
    del tape.actions[ex, code]
    revised = cash_notices.corrected(tape, [replace(notice, original=None)])
    assert revised.actions[ex, code][0]["cash"] == 1.4 and not tape.actions
    assert cash_notices.corrected(tape).sources["cashNotices"] == []


def test_only_missing_rows_are_stressed_and_each_alternative_is_replayed_independently():
    tape = quotes()
    i = tape.days.index(protocol.FIRST_SIGNAL)
    frame = signals.sample(tape, i)
    table = {c: (float(j + 8), 1.8) for j, c in enumerate(frame.codes[:-2])}
    table[frame.codes[0]] = (None, None)
    missing, scores = sensitivity.variations(frame, table)
    assert np.flatnonzero(missing).tolist() == [len(frame.codes) - 2, len(frame.codes) - 1]
    np.testing.assert_allclose(scores["MISSING_HIGH"] - scores["MISSING_LOW"], .5 * missing)
    np.testing.assert_allclose((scores["EP_ONLY"] + scores["ROE_PROXY_ONLY"]) / 2,
                               signals.scores(frame, table)["L4"])
    tape.valuations[protocol.FIRST_SIGNAL] = table
    reference = replay.replay(tape)["L4"][0]
    exp = sensitivity.challenge(tape, reference)
    assert exp["months"] == 3 and len(exp["variants"]) == 4
    assert exp["coverage"]["2022"]["selected"] == sum(len(r["targets"]) for r in reference.selections)
    assert all(r["windows"]["full"]["fills"] for r in exp["variants"].values())


def test_month_boundary_contribution_and_signed_regime_returns():
    dates = ["2024-12-31", "2025-01-02", "2025-01-27", "2025-02-05"]
    study = dict(periods={"holdout": dict(offset=0, until=3)}, dates=dates,
                 index=[100, 110, 110, 88], passive=[100, 110, 110, 99])
    window = dict(net=.25, leaders=[dict(contribution=.15), dict(contribution=.03)])
    strategy = dict(equity=[100, 105, 100, 125], windows={"holdout": window})
    assert statistics.month_points(dates[1:]) == [0, 2]
    row = sensitivity.dependence(study, strategy)
    assert row["completeThrough"] == "2025-01-27" and row["completeNet"] == 0.
    assert row["partialDays"] == 1 and row["partialNet"] == .25
    assert row["partialPassive"] == pytest.approx(-.10) and row["withoutLeaders"] == pytest.approx(.07)
    assert row["up"]["days"] == row["down"]["days"] == 1
    assert row["up"]["strategy"] == pytest.approx(.05) and row["down"]["strategy"] == .25


def test_desk_keeps_raw_record_separate_and_rejects_broken_supplement(tmp_path):
    end = protocol.END
    path = tmp_path / "paper-trading.db"
    study = dict(version=protocol.VERSION, dates=[protocol.FIRST_SIGNAL, str(end)], periods={},
                 coverage=dict(inputDigest=archive.fingerprint(archive.canonical({}))))
    main = results.save(tmp_path, end, study, {}, {})
    details = dict(version=results.NOTICE_REVIEW, originalDigest=main["digest"], strategies={})
    corrected = dict(study, supplement=details)
    with pytest.raises(ValueError, match="分开"):
        results.save(tmp_path, end, corrected, {}, {})
    saved = results.save(tmp_path, end, corrected, {}, {}, reviewed=True)
    view = desk.report(path)
    assert view["supplement"]["digest"] == saved["digest"] != view["digest"]
    assert view["study"] == study and "evidence" not in view["supplement"]
    (results.location(tmp_path, end, reviewed=True) / "report.json").write_text("broken")
    again = desk.report(path)
    assert again["digest"] == main["digest"] and "supplement" not in again and again["supplementError"]
