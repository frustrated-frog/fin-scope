"""Post-selection controls, position concentration and rights reconciliation. No return edits."""
import argparse
from collections import Counter
from pathlib import Path

from . import durable_report, factor_evidence as evidence, participation_archive as store
from . import participation_notices, path_report, path_study, replay, verify

CONTROL = "OVERNIGHT"
FAMILY = 77
KEY = dict(version="path-review-v1", summaries=[durable_report.SUMMARY, path_report.SUMMARY], family=FAMILY)


def tests(summaries):
    """Keep both original families. Add every nonprimary arm vs B, including duplicate paths."""
    groups = {}
    for summary in summaries:
        for name, part in summary["parts"].items():
            new = [(k, evidence.BASE) for k in part["metrics"] if k not in (summary["primary"], evidence.BASE)]
            rows = [dict(t) for t in part["tests"]] + evidence.contrast(part["months"], new)
            groups[summary["primary"], name] = dict(tests=rows)
    evidence.adjust(groups, FAMILY)
    return {name: item["tests"] for (primary, name), item in groups.items()
            if primary == path_report.model.MAIN}


def rights(orders):
    """600380 offered 2.4 rights per ten shares at CNY 4.70. This strategy never subscribed."""
    issue, ex, record = "600380", "2018-10-16", "2018-09-28"
    events = [o for o in orders if o["kind"] in ("UNVERIFIED", "CONFLICT", "UNEXPLAINED", "WRITE_DOWN")]
    if not events:
        return 0
    if len(events) != 1:
        raise ValueError("隔夜研究出现额外权益事件")
    e = events[0]
    prior, reference = verify.cents(e["prior"]), verify.cents(e["reference"])
    if ((e["code"], e["day"], e["kind"]) != (issue, ex, "UNEXPLAINED") or e["credited"] or e["bonus"]
            or prior != 924 or reference != (100 * prior + 24 * 470 + 62) // 124):
        raise ValueError("配股条款、入账或除权参考价不符")
    return participation_notices.held(orders, issue, record, ex)


def status(book, metric):
    curve = book["curve"]
    shares = rights(book["orders"])
    unresolved = sum(r.get("unresolved", 0) for r in curve)
    gaps = sum(r.get("longGaps", 0) for r in curve)
    stale = curve[-1].get("stale", 0)
    if (unresolved != int(shares > 0) or any(r.get("writeDowns") for r in curve)
            or unresolved + gaps + stale != metric["pending"]):
        raise ValueError("权益、减记、长停牌或期末标记未核平")
    return dict(rights=int(shares > 0), gaps=int(gaps > 0), stale=int(stale > 0), flagged=int(metric["pending"] > 0))


def audit_books(root, raw):
    counts = Counter()
    for trial in raw["trials"]:
        books = store.unpack(path_study.folder(root), trial["proof"])
        for group, cases in books.items():
            for case, book in cases.items():
                counts.update(status(book, trial["accounts"][group][case]))
                counts["books"] += 1
        del books
    if counts["books"] != raw["checks"]["accounts"]:
        raise ValueError("逐本权益核对不完整")
    return dict(counts)


def review(part, contrasts):
    test, = [t for t in contrasts if t["left"] == CONTROL and t["right"] == evidence.BASE]
    a, b = (part["metrics"][k]["base"] for k in (CONTROL, evidence.BASE))
    symbol, gain = part["attribution"][CONTROL]["gains"][0]
    edge = a["net"] - b["net"]
    months = [m["nets"][CONTROL] - m["nets"][evidence.BASE] for m in part["months"] if m["complete"]]
    windows = {}
    for mode in ("cash", "carry"):
        pairs = [(w[mode][CONTROL], w[mode][evidence.BASE]) for w in part["windows"]]
        valid = [(x, y) for x, y in pairs if not x["flagged"] and not y["flagged"]]
        windows[mode] = dict(comparable=len(valid), wins=sum(x["net"] > y["net"] for x, y in valid))
    return dict(test=test, positiveMonths=sum(x > 0 for x in months), edge=edge,
                largest=symbol, pnl=gain, edgeLessLargest=edge - gain / replay.CASES["base"][0], clear=windows)


def run(root, *, check_only=False):
    parent = store.parent(root)
    folder = path_study.folder(root)
    source = store.read_file(folder / "report.json", path_study.identity(parent))
    if not source or source["digest"] != path_report.SOURCE:
        raise ValueError("缺少价格路径原始档案")
    path_study.validate(root, parent, source["result"])
    durable, path = durable_report.read(root), path_report.read(root)
    if not durable or not path:
        raise ValueError("两轮配对档案必须齐备")
    contrasts = tests((durable, path))
    result = {}
    for name, part in path["parts"].items():
        counts = audit_books(root, source["result"][name])
        if counts["flagged"] != sum(part["pending"].values()):
            raise ValueError("权益标记总数不符")
        result[name] = dict(books=counts, **review(part, contrasts[name]))
        print(name, result[name], flush=True)
    item = store.finish(folder / "review.json", KEY, result, check_only)
    print(item["digest"])
    return item


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="隔夜强势的事后多重选择与逐账权益核对")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.root, check_only=args.verify)
