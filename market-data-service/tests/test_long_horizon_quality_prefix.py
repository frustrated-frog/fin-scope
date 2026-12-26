from copy import deepcopy
from datetime import date

import pytest

from finscope_market_data.long_horizon import quality_prefix as prefix


def test_earlier_close_includes_executions_but_excludes_unplaceable_signals():
    marker = date(2022, 12, 30)
    signals = [dict(day="2022-11-30"), dict(day=str(marker))]
    book = dict(capital=250_000, curve=[dict(day=str(marker)), dict(day="2023-01-03")],
                orders=[dict(day=str(marker)), dict(day="2023-01-03")],
                selections=deepcopy(signals), contributions=[{"a": 1}, {"b": 2}])
    books = {"REPORT": {"base": book}}
    snapshot = prefix.summarize(books, signals, marker)
    assert snapshot["scores"] == signals[:1]
    for field in ("orders", "selections", "curve", "contributions"):
        book[field][-1]["modified"] = 1
    assert prefix.summarize(books, signals, marker) == snapshot
    for field in ("orders", "selections", "curve", "contributions"):
        older = deepcopy(books)
        older["REPORT"]["base"][field][0]["modified"] = 1
        assert prefix.summarize(older, signals, marker) != snapshot
    with pytest.raises(ValueError, match="截点"):
        prefix.summarize(books, signals, date(2022, 12, 29))
    with pytest.raises(ValueError, match="未登记"):
        prefix.record(None, date(2023, 1, 1))


def test_overlap_keeps_code_gaps_and_changed_values_visible(tmp_path, monkeypatch):
    day = "2021-12-31"
    monkeypatch.setattr(prefix.quality_inputs, "needed", lambda _: [("ratios", day)])
    current = {"000001": [20, 2, 40, 4], "300001": [10, 2, 3, 4], "600001": [50, 0, 3, 1]}
    monkeypatch.setattr(prefix.quality_inputs, "read", lambda *_: {"result": current})
    earlier = [("000001", "", 20, 40, 2), ("300001", "", 10, 4, 3), ("688001", "", 22, 13, 0)]
    monkeypatch.setattr(prefix.archive, "valuation_rows", lambda *_: (earlier, ""))
    days = [day, "2022-01-04"]
    info = prefix.overlap(tmp_path, days)
    assert info == dict(days=1, matched=1, extra=1, absent=1, changed=1, changedCodes=1,
                        fields={"cap": 0, "pe": 1}, disclosedPairs=None)
    monkeypatch.setattr(prefix.quality_inputs, "snapshot_dates", lambda _: {})
    with pytest.raises(ValueError, match="代码"):
        prefix.overlap(tmp_path, days, align={("ratios", day): deepcopy(current)})
    aligned = deepcopy(current)
    aligned["688001"] = [22, 3, 13, 4]
    del aligned["600001"]
    prefix.overlap(tmp_path, days, align={("ratios", day): aligned})
    assert aligned["300001"] == [10, 2, 4, 4] and current["300001"][2] == 3


def test_earlier_score_and_each_stress_digest_are_bound_to_the_report(tmp_path, monkeypatch):
    from test_long_horizon_quality_study import prepare
    from finscope_market_data.long_horizon import quality_study
    base, dates, tape = prepare(tmp_path, monkeypatch)
    monkeypatch.setattr(prefix.verify, "PREFIXES", (date.fromisoformat(dates[-1]),))
    monkeypatch.setattr(prefix, "overlap", lambda *_: {})
    old_read = prefix.results.read

    def original(*args, **kwargs):
        study = old_read(*args, **kwargs)
        if not kwargs.get("reviewed"):
            study["study"]["coverage"] = dict(inputDigest=prefix.sealed.digest(tape.sources))
            study["digest"] = "original"
        return study

    monkeypatch.setattr(prefix.results, "read", original)
    through = prefix.verify.PREFIXES[0]
    moment = prefix.record(tmp_path, through)
    assert moment["signals"] == 3 and moment["paths"] == 25
    report = quality_study.run(tmp_path)
    assert prefix.compare(tmp_path) == dict(report=report["digest"], prefixes=[moment], valuations={})
    monkeypatch.setattr(prefix, "summarize", lambda *_: {})
    with pytest.raises(ValueError, match="交易路径变化"):
        prefix.compare(tmp_path)
