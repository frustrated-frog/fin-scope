from copy import deepcopy

import numpy as np
import pytest

from finscope_market_data.long_horizon import early_archive, early_audit as audit, early_protocol as spec
from finscope_market_data.long_horizon import early_public, market, replay


def test_cutoff_removes_future_codes_quotes_distributions_valuations_and_revisions():
    bars = np.zeros((3, 2), dtype=market._BAR)
    bars["close"][:, 0] = 10.
    bars["close"][-1, 1] = 5.
    dates = ("2018-12-27", "2018-12-28", "2019-01-02")
    tape = market.Tape(dates, ("000001", "000002"), bars, np.ones(3), np.ones(3),
                       {(d, "000001"): [] for d in dates}, {d: {} for d in dates}, {})
    key = ("income", "2017-12-31")
    data = {key: {"000001": [dates[0], dates[0]], "000002": [dates[0], dates[-1]]},
            ("ratios", dates[-1]): {}, ("cash", dates[-1]): {}}
    short, inputs = audit.truncate(tape, data, dates[1])
    assert short.codes == ("000001",) and short.bars.shape == (2, 1)
    assert list(short.valuations) == [dates[0]] and (dates[-1], "000001") not in short.actions
    assert inputs == {key: {"000001": [dates[0], dates[0]]}}
    assert len(data[key]) == 2


def fixture():
    parts, audit_parts = {}, {}
    prefixes = [dict(through=d, paths=10 if i == 0 else 35, signals=sum(s < d for s in spec.months()), digest="ok")
                for i, d in enumerate(audit.CUTOFFS)]
    for name, rules in spec.RULES.items():
        accounts = {k: {c: dict(pending=0, net=0.) for c in replay.CASES} for k in rules}
        row = dict(start="2019", end="2021", signal="2019", references={}, kind="full", accounts=accounts)
        parts[name] = dict(launches=[row])
        effects = {k: dict(full=dict(net=0., shared=.01, added=.01, omitted=-.02)) for k in rules if k != "EP_ONLY"}
        audit_parts[name] = dict(changes=dict.fromkeys(rules, 0), effects=effects)
    current = dict(parts=parts)
    proof = dict(prefixes=prefixes, parts=audit_parts, outcomes=audit.outcomes(current, current))
    return current, {"result": proof}


def test_relative_attribution_must_balance_and_all_predeclared_truncations_must_exist():
    current, proof = fixture()
    early_public.validate(proof, current, current)
    for change in (lambda r: r["prefixes"].pop(), lambda r: r["prefixes"][1].update(paths=34),
                   lambda r: r["outcomes"].update(changed=1),
                   lambda r: r["parts"]["quality"]["effects"]["LOCK"]["full"].update(omitted=-.01)):
        damaged = deepcopy(proof)
        change(damaged["result"])
        with pytest.raises(ValueError):
            early_public.validate(damaged, current, current)
    previous = deepcopy(current)
    previous["parts"]["value"]["launches"][0]["start"] = "2018"
    with pytest.raises(ValueError, match="区间"):
        audit.outcomes(previous, current)


def test_optional_archive_never_implicitly_launches_and_rejects_symlink(tmp_path):
    assert early_public.public(tmp_path) is None
    assert not early_archive.folder(tmp_path).exists()
    target = audit.path(tmp_path)
    target.parent.mkdir(parents=True)
    target.symlink_to(tmp_path / "missing.json")
    with pytest.raises(ValueError, match="跨期核验"):
        early_public.public(tmp_path)
