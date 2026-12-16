from copy import deepcopy
from types import SimpleNamespace

import pytest

from finscope_market_data.paper import (
    cross_flow_snapshot,
    cross_mechanism_study,
    cross_migration,
)

DAY = "2026-09-28"


def base_frame():
    return {f"{i:06}": {"industry": "行业甲" if i <= 4 else "行业乙", "avg_amount_20": 100.,
                     "prior_flows": [-1., -3., 1., 1., 3., i]} for i in range(8, 0, -1)}


def test_archived_signals_used_exactly_for_legacy_turnover_revision():
    frame = base_frame()
    sector = cross_migration.attach(frame)
    updated = base_frame()
    updated["000001"]["avg_amount_20"] += .0000001
    assert cross_migration.attach(deepcopy(updated)) != sector
    assert cross_migration.attach(updated, frozen=sector) == sector
    assert updated["000001"]["migration"] == frame["000001"]["migration"]


@pytest.mark.parametrize("change", ["industry", "flow", "missing", "amount"])
def test_legacy_never_swallows_changed_membership_direction_or_relative_flow(change):
    frame = base_frame()
    saved = cross_migration.attach(deepcopy(frame))
    if change == "industry":
        frame["000001"]["industry"] = "行业乙"
    elif change == "flow":
        frame["000001"]["prior_flows"][0] += 1e-7
    elif change == "amount":
        frame["000001"]["avg_amount_20"] += 2
    else:
        frame.pop("000001")
    with pytest.raises(ValueError, match="行业资金成分|行业或资金强度|两个资金窗口"):
        cross_migration.attach(frame, frozen=saved)


def fixture(root):
    frame = base_frame()
    sector = cross_migration.attach(frame)
    frames = {DAY: frame}
    selection = SimpleNamespace(root=root, sessions={})
    bar = {"open": 13., "high": 13., "low": 12., "close": 12.8, "volume": 12300}
    panel = SimpleNamespace(prices={"SZ:000001": {DAY: (13, 12.8, "QFQ", 12300, 150000)}})
    ref = cross_flow_snapshot.freeze(selection, "migration", frames,
                                     openings={DAY: {"000001": bar}}, panel=panel)
    session = {"universe": 10, "ready": list(frame), "candidates": list(frame), "migration": sector,
               "flowCoverage": {"screened": 8, "complete": 8}, "weights": {"1": .3}, "allocations": [{}, {}]}
    parent = {"validation": {"flowSnapshot": ref}, "selection": {"sessions": {DAY: session}}}
    return selection, parent, frames


def test_snapshot_keeps_order_excludes_parent_decisions_and_bypasses_current_feed(tmp_path, monkeypatch):
    selection, parent, frames = fixture(tmp_path)
    panel = SimpleNamespace(days=[DAY], prices={})
    program = SimpleNamespace(holdoutDays=1)
    seen = []

    def phase(panel, program, runtime, selection, days, rows, *args, **kwargs):
        assert kwargs["frozen"][DAY]["000001"]["high"] == 13
        seen.append(rows)
        return {}, {"curve": [], "indexCurve": {}}

    monkeypatch.setattr(cross_mechanism_study, "run_phase", phase)
    result = cross_mechanism_study.evaluate(panel, program, None, 10000, selection, "migration",
                                             DAY, True, parent=parent)
    assert result[-1]["flowSnapshot"] == parent["validation"]["flowSnapshot"]
    assert seen == [frames, frames] and list(seen[0][DAY]) == list(frames[DAY])
    assert panel.prices["SZ:000001"][DAY] == (13, 12.8, "QFQ", 12300, 150000)
    assert not {"weights", "control", "allocations"} & selection.sessions[DAY].keys()
    assert selection.sessions[DAY]["migration"] == parent["selection"]["sessions"][DAY]["migration"]


@pytest.mark.parametrize("change", ["order", "bytes", "missing", "day", "path", "mechanism"])
def test_snapshot_failure_never_falls_back_to_new_observations(tmp_path, change):
    selection, parent, _ = fixture(tmp_path)
    path = next((tmp_path / "strategy-trials" / "flow-frames").glob("*.json"))
    if change == "order":
        parent["selection"]["sessions"][DAY]["ready"].reverse()
    elif change == "bytes":
        path.write_bytes(path.read_bytes() + b" ")
    elif change == "missing":
        path.unlink()
    elif change == "path":
        parent["validation"]["flowSnapshot"]["digest"] = "../other"
    days = [DAY] if change != "day" else ["2026-09-29"]
    with pytest.raises(ValueError, match="快照"):
        cross_flow_snapshot.restore(selection, "inflow" if change == "mechanism" else "migration", days, parent, SimpleNamespace(prices={}))


def test_legacy_post_trade_differences_are_audited_without_replacing_returns():
    before = {"trades": [{"code": "000001", "net": 12., "entryChange": [.15, None]}]}
    after = deepcopy(before)
    after["trades"][0]["entryChange"][0] = .1500001
    drift = cross_flow_snapshot.check_review(before, after, legacy=True)
    assert drift[0]["original"] == [.15, None] and drift[0]["replay"] == [.1500001, None]
    with pytest.raises(ValueError):
        cross_flow_snapshot.check_review(before, after, legacy=False)
    after["trades"][0]["net"] += .00000001
    with pytest.raises(ValueError):
        cross_flow_snapshot.check_review(before, after, legacy=True)


def test_original_minute_archive_precedes_new_source_and_is_not_inferred_from_fill(tmp_path):
    import json
    import os

    from finscope_market_data.paper.cross_trial_tape import VerifiedOpeningTape

    folder = tmp_path / "alpha-raw-open"
    folder.mkdir()
    value = {"open": 16.5, "high": 16.5, "low": 16.17, "close": 16.25, "volume": 123000}
    for code, stamp in [("000700", 100), ("000701", 200)]:
        path = folder / f"{code}-{DAY}-{DAY}.json"
        path.write_text(json.dumps({DAY: {"first": value}}))
        os.utime(path, (stamp, stamp))
    saved = cross_flow_snapshot.legacy_openings(tmp_path, [DAY], "1970-01-01T00:02:30+00:00")
    assert saved == {DAY: {"000700": value}}
    tape = VerifiedOpeningTape(SimpleNamespace(root=tmp_path, sessions={DAY: {"000700": 1}}), [DAY])
    tape.frozen_openings = saved
    tape.minutes.data["000700"] = {DAY: {"first": {**value, "high": 16.61}}}
    assert tape.openings(DAY, {"000700"})["000700"].high == 16.5
    assert tape.captured_openings == saved
