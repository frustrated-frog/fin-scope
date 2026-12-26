"""Run the pre-registered 47- and 33-month historical replays. All accounts start in cash."""
import argparse
from collections import Counter
import logging
from pathlib import Path

from . import analysis, early_accounts, early_archive, early_evidence as evidence, early_market
from . import early_protocol as spec, early_repair, early_sources, quality_archive, quality_evidence, statistics

LOG = logging.getLogger(__name__)


def issues(books):
    counts = Counter()
    examples = []
    for key, group in books.items():
        for case, book in group.items():
            rows = book["curve"]
            totals = analysis.totals(rows)
            counts.update({k: totals[k] for k in ("actions", "unresolved", "basisGaps", "longGaps", "writeDowns")})
            counts["staleAtEnd"] += rows[-1].get("stale", 0)
            if case == "base":
                examples.extend(dict(rule=key, **e) for e in book["orders"] if e["kind"] in analysis.ISSUES)
    return dict(counts=dict(counts), events=examples)


def part(root, name, tape, refs, samples, *, check_only):
    dates = evidence.dates_for(name)
    offset = tape.days.index(dates[0])
    if list(tape.days[offset:]) != dates:
        raise ValueError("原始行情与早期区间日期不一致")
    rules = spec.RULES[name]
    grid = {i: s for i, s in samples.items() if i >= offset}
    nav = {k: refs[k][offset:].tolist() for k in evidence.references(name)}
    columns = {code: i for i, code in enumerate(tape.codes)}
    rows, checks, selections = [], Counter(), {}
    for kind, a, b in evidence.starts(dates):
        accounts, books, audit = early_accounts.launch(tape, grid, columns, a + offset, b + offset, rules)
        checks.update(audit)
        proof = quality_archive.save_in(early_archive.folder(root), books, check_only=check_only)
        funds = {k: statistics.change(nav[k], a, b) for k in evidence.references(name)}
        rows.append(dict(kind=kind, signal=dates[a], start=dates[a + 1], end=dates[b], days=b-a,
                         accounts=accounts, references=funds, proof=proof, issues=issues(books)))
        if kind == "full":
            paths = {k: group["base"] for k, group in books.items()}
            for key, path in paths.items():
                nav[key] = [path["capital"], *(r["equity"] for r in path["curve"])]
            if name == "quality":
                selections = quality_evidence.selections(grid, paths, rules=rules)
            del paths
        del books
        if kind == "full" or len(rows) % 5 == 0:
            LOG.info("%s 已验证 %s 个起点、%s 个账户、%s 笔成交", name, len(rows), checks["accounts"], checks["fills"])
    sequence = [dict(day=tape.days[i], market60=float(tape.index[i] / tape.index[i-60] - 1)) for i in grid]
    return dict(dates=dates, launches=rows, checks=dict(checks), nav=nav, selections=selections,
                comparison=quality_evidence.compare(dates, nav, sequence, family=spec.TESTS[name]),
                years=quality_evidence.yearly(dates, nav), summary=evidence.summary(name, rows))


def run(root, *, check_only=False):
    prices, bars = early_repair.load(root)
    files = early_archive.sources(root)
    data, inputs = early_sources.load(root)
    tape, refs = early_market.build(prices, bars, data, inputs)
    samples = early_market.frames(tape, data)
    signals = [s.audit for s in samples.values()]
    coverage = quality_evidence.coverage_summary([s["reports"] for s in signals if "reports" in s])
    LOG.info("早期 %d 次收盘信号、%d 期财报计算完成", len(signals), coverage["signals"])
    parts = {name: part(root, name, tape, refs, samples, check_only=check_only) for name in spec.STARTS}
    evidence.correct(parts)
    report = dict(parts=parts, signals=signals, sources=files, coverage=coverage, market=tape.coverage())
    return early_archive.finish(root, report, prices, check_only=check_only)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="离线重放早期多起点现金账户，核验所有成交与九项比较")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    logging.basicConfig(level=logging.INFO)
    output = run(args.root, check_only=args.verify)
    LOG.info("早期复验已核对 %s", output["digest"])
    for key, group in output["parts"].items():
        LOG.info("%s %s", key, group["checks"])
