from copy import deepcopy
from datetime import datetime

import pytest

from finscope_market_data.long_horizon import archive, protocol, starts
from finscope_market_data.paper import cross_experiment_archive as sealed
from test_long_horizon_verify import quotes


def test_fifty_launches_exclude_final_incomplete_month_and_distinguish_holdout():
    days = protocol.dates()
    dates = days[days.index(protocol.FIRST_SIGNAL):]
    full, hold, *rolling = starts.launches(dates)
    assert dates[full[2]] == dates[hold[2]] == "2026-12-25"
    assert dates[hold[1]] == "2024-12-31"
    assert len(rolling) == 48
    assert dates[rolling[0][2]] == "2022-12-30"
    assert dates[rolling[-1][2]] == "2026-11-30"
    assert sum(dates[a][5:7] == "12" for _, a, b in rolling) == 4


def test_fresh_books_ignore_past_inventory_and_keep_same_signals_between_cost_scenarios():
    tape = quotes()
    samples = starts.frames(tape)
    columns = {code: j for j, code in enumerate(tape.codes)}
    first, later, last = samples
    _, earlier = starts.launch(tape, samples, columns, first, last)
    metrics, proof = starts.launch(tape, samples, columns, later, last)
    assert set(metrics) == set(starts.RULES)
    for key in metrics:
        original = proof[key]["base"]
        assert original["selections"][0]["day"] == tape.days[later]
        assert all(e["kind"] == "BUY" for e in original["orders"] if e["day"] == tape.days[later + 1])
        assert original["curve"][0]["day"] == tape.days[later + 1]
        assert proof[key]["delay"]["curve"][0]["cash"] == 250000
        assert proof[key]["larger"]["capital"] == 1000000 and proof[key]["smaller"]["capital"] == 100000
        assert proof[key]["friction"]["curve"][0]["fees"] > original["curve"][0]["fees"]
        assert len(earlier[key]["base"]["selections"]) == 2
    with pytest.raises(ValueError, match="月末信号"):
        starts.launch(tape, samples, columns, later + 1, last)


def test_aggregate_keeps_losses_and_pending_windows_but_not_continuous_cases():
    def row(kind, net):
        book = dict(net=net, drawdown=-.12, pending=int(net < 0))
        return dict(kind=kind, references={"000300": 0., "512890": .1},
                    accounts={key: dict.fromkeys(starts.replay.CASES, book) for key in starts.RULES})
    rows = [row("holdout", 1.), row("year", -.05), row("year", .05), row("year", .15)]
    summary = starts.summarize(rows)["L4"]["base"]
    assert summary["count"] == 3 and summary["losses"] == summary["pending"] == 1
    assert summary["median"] == .05 and summary["wins"] == {"000300": 2, "512890": 1}
    assert summary["minimum"] == -.05 and summary["maximum"] == .15


def test_reject_different_archive_or_missing_cash_ledger(tmp_path):
    dates = protocol.dates()
    dates = dates[dates.index(protocol.FIRST_SIGNAL):]
    original = dict(digest="original", study={"dates": dates})
    reviewed = dict(digest="reviewed")
    styles = dict(digest="styles")
    through = protocol.END
    directory = starts.folder(tmp_path, through)
    proof = archive.fingerprint(b"sample")
    ledger = directory / (proof + ".json.gz")
    archive.publish(ledger, b"sample")
    rows = []
    accounts = {key: {case: dict(net=.1, pending=0, drawdown=-.05) for case in starts.replay.CASES}
                for key in starts.RULES}
    for kind, a, b in starts.launches(dates):
        rows.append(dict(kind=kind, signal=dates[a], start=dates[a + 1], end=dates[b], days=b - a, proof=proof,
                         accounts=deepcopy(accounts), references={"000300": .05}))
    payload = dict(launches=rows, summary=starts.summarize(rows))
    sealed.publish(directory / "report.json", starts.identity(original, reviewed, styles),
                   datetime.now(archive.ZONE), payload)
    assert starts.read(tmp_path, through, original, reviewed, styles)["summary"] == payload["summary"]
    with pytest.raises(ValueError, match="不符"):
        starts.read(tmp_path, through, original, reviewed, dict(digest="new"))
    ledger.unlink()
    with pytest.raises(ValueError, match="不能核验"):
        starts.read(tmp_path, through, original, reviewed, styles)
