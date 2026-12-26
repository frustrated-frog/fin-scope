from datetime import datetime

import numpy as np
import pytest

from finscope_market_data.long_horizon import archive, earnings_check as checks, signals, starts
from finscope_market_data.paper import cross_experiment_archive as sealed
from test_long_horizon_verify import quotes


def test_missing_and_invalid_valuations_are_neutral_except_for_stress_cases():
    tape = quotes()
    frame = signals.sample(tape, 60)
    pe = [-1., 5., 10., 0., None, np.nan]
    values = {str(code): (value, 1.) for code, value in zip(frame.codes, pe)}
    quiet = np.linspace(0., 1., len(frame.codes))
    scores, missing = checks.variations(frame, values, quiet, None)
    assert missing == set(frame.codes[3:]) and "LAG" not in scores
    assert np.allclose(scores["L1"], quiet)
    assert np.allclose(scores["VALUE"][:5], [0., 1., .5, .5, .5])
    assert np.allclose(scores["HIGH"][:3], scores["LOW"][:3])
    assert np.allclose(scores["HIGH"][3:] - scores["LOW"][3:], .5)
    assert np.allclose(scores["W25"] + scores["W75"], 2 * scores["EP_ONLY"])


def test_lag_uses_previous_month_and_never_silently_replaces_missing_first_signal():
    tape = quotes()
    first, second, third = starts.frames(tape)
    original = checks.frames(tape)
    for i in (first, second, third):
        tape.valuations[tape.days[i]] = {c: (float(1 + j), 2.) for j, c in enumerate(tape.codes)}
    updated = checks.frames(tape)
    assert not np.allclose(original[second][2]["LAG"], updated[second][2]["LAG"])
    tape.valuations[tape.days[second]] = {}
    changed = checks.frames(tape)
    assert np.allclose(changed[second][2]["LAG"], updated[second][2]["LAG"])
    assert not np.allclose(changed[second][2]["EP_ONLY"], updated[second][2]["EP_ONLY"])
    with pytest.raises(ValueError, match="推迟"):
        checks.backtest(tape, changed, checks.PAIRED, first)


def test_independent_cash_start_and_sealed_ledger_link(tmp_path):
    tape = quotes()
    samples = starts.frames(tape)
    first, second, _ = samples
    launches = []
    for kind, index in (("full", first), ("holdout", second)):
        accounts, _ = starts.launch(tape, samples, {c: i for i, c in enumerate(tape.codes)}, index, len(tape.days) - 1)
        launches.append(dict(kind=kind, accounts=accounts, signal=tape.days[index], start=tape.days[index + 1],
                             end=tape.days[-1], references={"512890": 0.}))
    stats = dict(digest="original", launches=launches)
    styles = dict(curves={"512890": [1.] * len(tape.days)})
    spans, books = checks.compare(tape, checks.frames(tape), stats, styles, tape.days)
    assert spans["full"]["pairedStart"] == spans["holdout"]["start"]
    assert spans["holdout"]["pairedStart"] == spans["holdout"]["start"]
    assert spans["full"]["rows"]["LAG"]["months"] == 2
    assert spans["full"]["rows"]["EP_ONLY"]["months"] == 3
    assert books["full"]["LAG"]["curve"] == books["full"]["ALIGNED"]["curve"]
    assert checks.read(tmp_path, stats) is None
    directory = checks.folder(tmp_path)
    proof = archive.fingerprint(b"ledger")
    ledger = directory / (proof + ".json.gz")
    archive.publish(ledger, b"ledger")
    sealed.publish(directory / "report.json", checks.identity(stats), datetime.now(archive.ZONE),
                   dict(intervals=spans, proof=proof))
    assert checks.read(tmp_path, stats)["baseline"] == "original"
    with pytest.raises(ValueError, match="不符"):
        checks.read(tmp_path, {"digest": "different"})
    ledger.write_bytes(b"broken")
    with pytest.raises(ValueError, match="变更"):
        checks.read(tmp_path, stats)
