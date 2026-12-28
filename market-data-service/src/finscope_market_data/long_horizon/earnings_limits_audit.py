"""Account-level validation and carry paths for the fixed limit comparison."""
from collections import Counter

from . import earnings_issues as issues, earnings_limits as limits, earnings_limits_check as check
from . import earnings_limits_stats as stats, earnings_review as review, income_protocol as spec
from . import participation_archive as store, participation_risk as risk, replay

COUNTS = ("rights", "conflicts", "writeDowns", "longGaps", "endStale", "basisGaps", "exchanges", "pending")


def inspect(book, metric, original):
    curve, events = book["curve"], book["orders"]
    if original:
        conflict, _, lost = check.exposure(book)
        reviewed = [e for e in events if e["kind"] not in ("CONFLICT", "WRITE_DOWN")]
    else:
        conflict, lost, reviewed = False, False, events
    rights = issues.rights(reviewed)
    end = curve[-1].get("stale", 0)
    counters = Counter()
    for row in curve:
        for k in ("unresolved", "writeDowns", "basisGaps", "longGaps", "exchanges"):
            counters[k] += row.get(k, 0)
    if (counters["unresolved"] != len(rights) + int(conflict) or counters["writeDowns"] != int(lost)
            or counters["basisGaps"] != metric["basisGaps"]
            or counters["basisGaps"] != sum(e["kind"] == "BASIS_GAP" for e in events)
            or counters["exchanges"] != sum(e["kind"] == "EXCHANGE" for e in events)
            or metric["pending"] != counters["unresolved"] + int(lost) + end + counters["longGaps"]):
        raise ValueError("权益标记与配股、分红冲突、减记、长期停牌或末日无成交不符")
    return dict(rights=len(rights), conflicts=int(conflict), writeDowns=int(lost), longGaps=counters["longGaps"],
                endStale=end, basisGaps=counters["basisGaps"], exchanges=counters["exchanges"],
                pending=int(metric["pending"] > 0))


def collect(directory, name, source, data, *, original):
    dates = source["dates"]
    windows = spec.windows(name, dates)
    totals = {key: Counter() for key in limits.RULES}
    result = {}
    for (kind, a, b), trial in zip(windows, data["trials"], strict=True):
        books = store.unpack(directory, trial["proof"])
        if set(books) != set(limits.RULES) or any(group.keys() != replay.CASES.keys() for group in books.values()):
            raise ValueError("限制研究缺少对照规则或情景")
        if kind == "full":
            result["carry"] = review.paths(books, windows[1:], rule_keys=limits.RULES)
            result["months"] = review.monthly(books, dates, spec.endpoints(name, dates))
        for key, group in books.items():
            for case, book in group.items():
                metric = trial["accounts"][key][case]
                risk.account(book, dates[a:b+1], metric, case)
                totals[key].update(inspect(book, metric, original))
        del books
    result["risk"] = {k: dict(v) for k, v in totals.items()}
    if original:
        result["tests"] = stats.paired(result["months"])
    return result


def validate(name, source, data, proof, *, original):
    risk.validate(name, source, data, proof["carry"], rule_keys=limits.RULES, original=limits.B)
    if set(proof["risk"]) != set(limits.RULES):
        raise ValueError("限制账户权益标记不完整")
    for key, row in proof["risk"].items():
        metrics = [m for t in data["trials"] for m in t["accounts"][key].values()]
        if (set(row) != set(COUNTS) or any(type(n) is not int or n < 0 for n in row.values())
                or row["pending"] != sum(m["pending"] > 0 for m in metrics)
                or row["basisGaps"] != sum(m["basisGaps"] for m in metrics)
                or sum(row[k] for k in COUNTS[:5]) != sum(m["pending"] for m in metrics)):
            raise ValueError("限制核查标记与独立账户不符")
    total = Counter()
    for row in proof["risk"].values():
        total.update(row)
    expected = (52, 20, 0) if original and name == "latest" else (0, 0, 0 if original else 30)
    if (total["conflicts"], total["writeDowns"], total["exchanges"]) != expected:
        raise ValueError("初版与公告复核的权益记录错位")
    if original:
        stats.validate(name, proof["months"], proof["tests"])
    elif "tests" in proof:
        raise ValueError("事后记账情景不能重复做检验")
