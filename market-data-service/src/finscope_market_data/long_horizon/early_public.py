"""Read-only cross-period evidence. A missing or invalid optional archive cannot replace the main study."""
from collections import Counter
from math import isclose

from ..paper import cross_experiment_archive as sealed
from . import early_archive, early_audit, early_protocol as spec, replay


def validate(item, prior, current):
    evidence = item["result"]
    if evidence["outcomes"] != early_audit.outcomes(prior, current):
        raise ValueError("跨期权益复核的变更数量不符")
    for cut, day in zip(evidence["prefixes"], early_audit.CUTOFFS, strict=True):
        count = sum(len(rules) for key, rules in spec.RULES.items() if spec.STARTS[key] < day)
        if (cut["through"] != day or cut["paths"] != count * len(replay.CASES)
                or cut["signals"] != sum(d < day for d in spec.months()) or not cut["digest"]):
            raise ValueError("历史截点核验缺失")
    for key, rules in spec.RULES.items():
        part = evidence["parts"][key]
        base = current["parts"][key]["launches"][0]["accounts"]
        if set(part["changes"]) != set(rules) or set(part["effects"]) != set(rules) - {"EP_ONLY"}:
            raise ValueError("跨期归因缺少对照规则")
        for rule, effect in part["effects"].items():
            net = base[rule]["base"]["net"] - base["EP_ONLY"]["base"]["net"]
            total = sum(effect["full"][field] for field in ("shared", "added", "omitted"))
            if (not isclose(total, net, abs_tol=1e-9)
                    or not isclose(effect["full"]["net"], net, abs_tol=1e-9)):
                raise ValueError("跨期逐股收益与已封存账户不符")


def public(root):
    path = early_audit.path(root)
    if not path.exists() and not path.is_symlink():
        return None
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 256 * 1024:
        raise ValueError("跨期核验摘要无效")
    prior = early_archive.read(root)
    current = early_archive.read(root, prior) if prior else None
    if not current:
        raise ValueError("跨期复验缺少对应账户")
    item = sealed.read(path, early_audit.identity(current))
    validate(item, prior, current)
    # Do not send per-order events, price-archive members or redundant score snapshots to the browser.
    current.pop("signals")
    current.pop("market")
    current["bounds"]["changes"] = len(current["bounds"].pop("differences"))
    current["audit"] = dict(item["result"], digest=item["digest"])
    current["cases"] = {k: dict(capital=c, friction=f, delay=d) for k, (c, f, d) in replay.CASES.items()}
    for part in current["parts"].values():
        counts = Counter()
        for row in part["launches"]:
            counts.update(row.pop("issues")["counts"])
            row.pop("proof")
        part["events"] = dict(counts)
    return current
