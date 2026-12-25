import json
import sqlite3
from datetime import datetime, timedelta

import pytest
from test_momentum_trial import DAYS, START, at, insert, window

from finscope_market_data.paper import decision_inputs, forward_attribution
from finscope_market_data.paper import momentum_experiment as experiment
from finscope_market_data.paper import momentum_selection as selection
from finscope_market_data.paper.engine import (
    Rule,
    advance,
    new_book,
    ranked_codes,
    score,
)
from finscope_market_data.paper.existing_strategy_forward import MOMENTUM_KEY
from finscope_market_data.paper.lab import PaperLab

CODES = ["600001", "600002", "600003", "600004", "600005"]
RULE = Rule(
    name="选股复验",
    hypothesis="量价高分",
    slots=2,
    entry=0.05,
    exit=-0.02,
    minimumHoldSessions=2,
    terms=[
        {"feature": "momentum", "window": 2, "weight": 1},
        {"feature": "volumeSurprise", "window": 2, "weight": 1},
    ],
)
SPEC = {"parent": 1, "codes": CODES, "capital": 10000, "rule": RULE.model_dump()}


def tape(days=DAYS, previous=START):
    book = new_book(10000)
    rows = []
    for day in days:
        for clock in ["09:35", "09:40", "09:45", "10:05", "10:35", "15:00"]:
            end = at(day, clock)
            ready = end + timedelta(seconds=2)
            histories = {}
            for i, c in enumerate(CODES):
                last = (10 + i) if clock == "09:35" else (10 - i if clock == "10:05" else 10)
                bars = window(end, 10, last)
                if clock == "09:35" and i == 1:
                    bars[-1].volume *= 2
                if clock == "09:40":
                    bars[-1].open = 9.9
                histories[c] = bars
            point = advance(book, RULE, histories, end, ready, 10000)
            forward_attribution.record_marks(book, point)
            point.update(previousAt=previous, control=0, controlEvents=[])
            previous = point["at"]
            rows.append((previous, json.dumps(point), decision_inputs.encode(histories, CODES, ready, ready)))
    return rows


def test_entry_reorders_only_original_eligible_names_and_breaks_ties_by_code():
    scores = dict(zip(CODES, [0.05, 0.8, 0.049, None, -0.4]))
    priority = dict(zip(CODES, [1, 1, 9, 8, 7]))
    assert ranked_codes(scores) == [CODES[i] for i in (1, 0, 2, 4)]
    assert ranked_codes(scores, entry=0.05, entry_scores=priority) == [CODES[i] for i in (0, 1, 2, 4)]
    assert score(RULE, window(at(DAYS[0], "10:00"), 10, 11)) == 0.1


def test_target_portfolio_does_not_need_a_momentum_rule():
    end = at(DAYS[0], "10:00")
    histories = {CODES[0]: window(end, 10, 10)}
    point = advance(
        new_book(10000),
        None,
        histories,
        end,
        end,
        10000,
        decide=lambda *_: ({CODES[0]: 0.5}, {CODES[0]: 0.0}),
    )
    assert point["events"][0]["side"] == "BUY"
    assert point["events"][0]["budget"] == 5000


def test_full_replay_reconciles_ledger_preserves_exit_and_separates_marks_from_returns():
    rows = tape()
    result = selection.study(SPEC, rows, START, DAYS[0], audit=True)
    accounts = result["accounts"]
    base = accounts["original"]
    assert base["pnl"] == pytest.approx(json.loads(rows[-1][1])["equity"] - 10000)
    assert base["changedBuys"] == base["changedRanks"] == 0
    assert accounts["volumeSurprise"]["changedBuys"] > 0
    assert accounts["volumeSurprise"]["changedRanks"] == len(DAYS)
    for arm in accounts.values():
        assert sum(arm["stocks"].values()) == pytest.approx(arm["pnl"])
        assert arm["beforeFees"] == pytest.approx(arm["pnl"] + arm["fees"])
    assert result["observed"] == sum(result["coverage"].values()) == 30
    assert result["coverage"]["eligible"] == 5
    short = result["horizons"]["bars6"]
    assert short["frames"] == 5
    assert short["average"]["top"] == pytest.approx(-0.25)
    assert short["average"]["bottom"] == pytest.approx(-0.1)
    assert short["average"]["gap"] == pytest.approx(-0.05)
    assert short["average"]["volumeSurprise"] == pytest.approx(-0.1)
    assert result["horizons"]["bars12"]["average"]["ic"] is None
    assert result["horizons"]["nextClose"]["frames"] == 4
    assert result["horizons"]["secondClose"]["frames"] == 3
    match = short["matches"][0]
    assert match["openAt"][11:16] == "09:40" and match["end"].endswith("10:05")
    assert all(m["open"] == 10 and m["quantity"] > 0 for m in match["members"])
    assert short["buyFrames"] < short["frames"]
    assert short["average"]["buyGap"] == short["average"]["matchedGap"]


def test_endpoint_uses_trading_clock_skips_lunch_and_never_substitutes_later_dates():
    assert selection._end(at(DAYS[0], "11:15"), "bars6", DAYS) == (DAYS[0], "13:15")
    assert selection._end(at(DAYS[0], "14:35"), "bars6", DAYS) is None
    assert selection._end(at(DAYS[-1], "09:35"), "nextClose", DAYS) is None
    frames, _ = selection.replay_entries(SPEC, tape(), START, RULE, True)
    frames = [f for f in frames if f.at not in (at(DAYS[0], "09:45"), at(DAYS[1], "10:05"), at(DAYS[3], "15:00"))]
    coverage, horizons = selection.diagnose(frames, DAYS)
    assert coverage["noOpen"] == 1
    assert horizons["bars6"]["missing"] == 1
    assert horizons["nextClose"]["missing"] == horizons["secondClose"]["missing"] == 1
    for h in horizons.values():
        assert h["frames"] + h.get("missing", 0) + h.get("outside", 0) == coverage["eligible"]


def test_incomplete_frames_delayed_publication_and_flat_samples_are_explicit():
    frames, _ = selection.replay_entries(SPEC, tape(), START, RULE, True)
    frames[0].scores[CODES[-1]] = None
    frames[6].ready = at(DAYS[1], "14:56")
    frames[12].ready = at(DAYS[2], "10:28")
    frames[19 + 1].opens.pop(CODES[-1])
    frames[27].closes.pop(CODES[-1])
    coverage, horizons = selection.diagnose(frames, DAYS)
    assert coverage["partial"] == coverage["closed"] == coverage["noOpen"] == 1
    assert horizons["bars6"]["average"] is None
    assert horizons["bars6"]["matches"] == []
    assert horizons["bars12"]["average"]["buyGap"] is None


def test_means_are_equal_weighted_by_signal_day_and_ignore_unmeasurable_pairs():
    first = selection._mean([{"gap": 0.1, "ic": 0.2}, {"gap": 0.3, "ic": None}])
    avg = selection._mean([first, {"gap": 0.0, "ic": None}])
    assert avg["gap"] == pytest.approx(0.1)
    assert avg["ic"] == pytest.approx(0.2)


@pytest.mark.parametrize("field", ["scores", "equity", "previousAt", "payload"])
def test_corrupt_source_is_never_used(field):
    rows = tape()
    stamp, raw, payload = rows[0]
    point = json.loads(raw)
    if field == "payload":
        payload = None
    else:
        point[field] = None
    rows[0] = stamp, json.dumps(point), payload
    with pytest.raises(ValueError):
        selection.study(SPEC, rows, START, DAYS[0], audit=True)


def setup_selection_database(tmp_path, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return at(DAYS[-1], "17:00").astimezone(tz)

    monkeypatch.setattr(experiment, "datetime", Clock)
    path = tmp_path / "paper-trading.db"
    lab = PaperLab(path, lambda: None)
    original = RULE.model_copy(update={"minimumHoldSessions": None})
    with lab.db() as db:
        for key, identity, spec in [
            (1, "original", {**SPEC, "rule": original.model_dump(), "parent": None}),
            (37, MOMENTUM_KEY, SPEC),
        ]:
            db.execute("INSERT INTO paper_version VALUES(?,?,?,'{}',?)", (key, identity, json.dumps(spec), START))
        db.execute("INSERT INTO paper_account(id,started,book,status) VALUES(37,?,'{}','RUNNING')", (START,))
        insert(db, tape())
    return path


def test_separate_registration_forward_cutoff_and_no_account_writes(tmp_path, monkeypatch):
    path = setup_selection_database(tmp_path, monkeypatch)
    now = at(DAYS[-1], "18:00")
    assert "尚未登记" in experiment.report(path, 37, None, now, selection=True)["reason"]
    assert not experiment.path(path, selection=True).exists()
    before = path.read_bytes()
    saved = experiment.register(path, selection=True)
    assert experiment.register(path, selection=True) == saved
    assert before == path.read_bytes() and not experiment.path(path).exists()
    assert "尚未登记" in experiment.report(path, 37, DAYS[0], now, selection=True)["reason"]
    with pytest.raises(ValueError, match="编号"):
        experiment.report(path, 1, None, now, selection=True)
    future = saved["result"]["schedule"]
    rows = tape(future[:3], saved["result"]["lastAt"])
    with sqlite3.connect(path) as db:
        insert(db, rows)
    now = at(future[2], "14:58")
    result = experiment.report(path, 37, None, now, selection=True)
    assert result["observation"]["elapsed"] == 2
    period = result["observation"]["periods"][0]
    assert period["observed"] == 12 and period["end"] == future[1]
    assert period["horizons"]["secondClose"]["average"] is None
    assert period["accounts"]["original"]["buyCount"] == 2
    assert experiment.report(path, 37, future[0], now, selection=True)["observation"]["elapsed"] == 1
    with sqlite3.connect(path) as db:
        db.execute("DELETE FROM paper_decision_input WHERE at=?", (rows[0][0],))
    failure = experiment.report(path, 37, None, now, selection=True)
    assert failure["observation"]["periods"] == []
    assert failure["history"] == saved["result"]["history"]
