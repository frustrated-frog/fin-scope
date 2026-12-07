from datetime import datetime, timedelta
import json
from types import SimpleNamespace

import pytest

from finscope_market_data.paper import decision_inputs, quote_sensitivity, signal_horizons, signal_studies
from finscope_market_data.paper.engine import Rule, SHANGHAI
from finscope_market_data.paper.lab import PaperLab


def bar(day, clock, price, volume=50000):
    at = datetime.fromisoformat(f"2026-12-{day}T{clock}").replace(tzinfo=SHANGHAI)
    return SimpleNamespace(observed_at=at, open=price, close=price, high=price+.1, low=price-.1,
                           volume=volume, actionsVerified=True, actions=[])


def test_common_horizon_sample_keeps_original_top_picks_and_excludes_missing_intermediate_sessions():
    top, peer = "600001", "600002"
    data = {top: [bar("04", "14:55", 10), bar("07", "09:35", 12, 100), bar("08", "15:00", 13)],
            peer: [bar("04", "14:55", 10), bar("07", "09:35", 8), bar("08", "15:00", 8)]}
    windows = (signal_horizons.TAIL_WINDOWS[0], signal_horizons.TAIL_WINDOWS[-2])
    day = data[top][0].observed_at.date()

    def compare():
        return signal_horizons.compare(data, {day: {top: 2, peer: 1}}, 3200, slots=1, windows=windows,
                                       entry_clock="14:55")["rows"]

    opening, second = compare()
    assert opening["common"]["withUnsold"] == 1
    assert opening["common"]["gross"] == pytest.approx(.2)
    assert opening["common"]["poolExcess"] > 0
    assert second["common"]["measured"] == 1
    data[top].pop(1)
    opening, second = compare()
    assert second["available"]["measured"] == 0 and opening["common"]["net"] is None
    data[top].insert(1, bar("07", "09:35", 12))
    data[top][1].actions = [{"termsKnown": False}]
    assert compare()[1]["available"]["measured"] == 0


def test_quote_revisions_can_change_buys_but_never_reprice_the_execution(tmp_path):
    lab = PaperLab(tmp_path/"paper.db", lambda: None)
    rule = Rule(name="动量", hypothesis="比较", terms=[dict(feature="momentum", window=2, weight=1)],
                slots=1, entry=.02, exit=-.02)
    code = "600001"
    bars = [bar("07", t, x) for t, x in (("09:35", 10), ("09:40", 10), ("09:45", 10.5),
                                          ("09:50", 10), ("09:55", 11))]
    with lab.db() as db:
        db.execute("INSERT INTO paper_version VALUES(1,'test',?,'{}','2026-12-01')",
                   (json.dumps(dict(rule=rule.model_dump(), capital=3200)),))
        for n in (3, 4, 5):
            window = bars[:n]
            if n > 3:
                window = [bar("07", "09:35", 10.5), *window[1:]]
            end = window[-1].observed_at
            ready = end + timedelta(seconds=2)
            stamp = end.isoformat()
            db.execute("INSERT INTO paper_point VALUES(1,?,?)", (stamp, json.dumps(dict(scores={code: 0}))))
            db.execute("INSERT INTO paper_decision_input VALUES(1,?,?)",
                       (stamp, decision_inputs.encode({code: window}, [code], end, ready)))
        early = signal_studies.collect(lab.jobs, db, bars[3].observed_at)["revisions"]
        late = signal_studies.collect(lab.jobs, db, ready)["revisions"]
        assert quote_sensitivity.latest_inputs(db, 1, bars[0].observed_at) == []
    assert early["points"] == 1 and early["changedScores"] == 0
    assert late["points"] == 3 and late["changedBuys"] > 0 and late["changedFills"] > 0
    assert late["arms"]["当时行情"]["fills"] == 1
    assert late["arms"]["后续修订"]["fills"] == 0


def test_dated_publication_does_not_replace_later_results(tmp_path):
    def study(day):
        return dict(asOf=f"2026-12-{day}T15:00:00+08:00", revisions={"day": day})
    signal_studies.publish(tmp_path, study("08"))
    signal_studies.publish(tmp_path, study("07"))
    assert signal_studies.latest(tmp_path) == study("08")
    assert signal_studies.latest(tmp_path, "2026-12-07") == study("07")
    assert signal_studies.latest(tmp_path, "2026-12-06") == {}
