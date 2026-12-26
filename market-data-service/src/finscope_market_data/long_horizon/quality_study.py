"""Run or independently repeat all five historical rules. This module never collects or places orders."""
import argparse
from collections import Counter
import logging
from math import isclose
from pathlib import Path

from ..paper import cross_experiment_archive as sealed
from . import cash_notices, forward, market, protocol, quality_accounts, quality_archive, quality_evidence
from . import quality_inputs, quality_review, quality_scores, results, starts, statistics, style_funds
from .quality_scores import ORIGINAL, RULES

LOG = logging.getLogger(__name__)


def align(tape, dates, baseline, references):
    offset = tape.days.index(protocol.FIRST_SIGNAL)
    if list(tape.days[offset:]) != list(dates):
        raise ValueError("质量成长日历与原账户错位")
    for key, ref in references.items():
        if len(ref) != len(dates):
            raise ValueError(f"对照日期不完整 {key}")
    for row, (kind, a, b) in zip(baseline["launches"], starts.launches(dates), strict=True):
        if (kind != row["kind"] or row["signal"] != dates[a] or row["start"] != dates[a + 1]
                or row["end"] != dates[b] or row["days"] != b - a):
            raise ValueError("质量成长现金起点与原账户不一致")
        if any(not isclose(row["references"][k], statistics.change(v, a, b), abs_tol=1e-10)
               for k, v in references.items()):
            raise ValueError("基金或指数与原账户不一致")
    return offset


def backtest(root, tape, dates, baseline, references, samples, *, check_only, revised=False):
    offset = align(tape, dates, baseline, references)
    columns = {code: i for i, code in enumerate(tape.codes)}
    checks = Counter()
    curves, composition, rows = {}, {}, []
    for kind, a, b in starts.launches(dates):
        accounts, books, audit = quality_accounts.launch(tape, samples, columns, a + offset, b + offset)
        checks.update(audit)
        if kind == "full":
            paths = {key: books[key]["base"] for key in RULES}
            paths[ORIGINAL] = quality_archive.baseline_path(root, baseline["launches"][0])
            if any([r["day"] for r in path["curve"]] != list(dates[1:]) for path in paths.values()):
                raise ValueError("逐日账户时间不一致")
            curves = {k: [book["capital"], *(r["equity"] for r in book["curve"])] for k, book in paths.items()}
            composition = quality_evidence.selections(samples, paths)
            del paths
        proof = quality_archive.save_book(root, books, check_only=check_only, revised=revised)
        del books
        rows.append(dict(kind=kind, signal=dates[a], start=dates[a + 1], end=dates[b], days=b-a,
                         accounts=accounts, proof=proof))
        if kind != "year" or len(rows) % 10 == 0:
            LOG.info("已查 %d 个起点，%d 套账户，%d 笔成交", len(rows), checks["accounts"], checks["fills"])
    nav = {**curves, **references}
    coverage = [sample.audit for sample in samples.values()]
    years = quality_evidence.yearly(dates, nav)
    return dict(launches=rows, checks=dict(checks), curves=curves, signals=coverage, years=years,
                selections=composition, comparison=quality_evidence.compare(dates, nav, coverage),
                summary=quality_evidence.summarize(rows, baseline["launches"], years, coverage))


def run(root, *, check_only=False, align_ratios=False, revised=False):
    if align_ratios and not check_only:
        raise ValueError("只读复核才允许临时替换旧估值")
    baseline = forward.load_baseline(root)
    original = results.read(root)
    reviewed = results.read(root, reviewed=True)
    styles = style_funds.read(root, protocol.END, original)
    dates = original["study"]["dates"]
    initial = quality_archive.read(root, baseline, dates) if check_only or revised else None
    if (check_only or revised) and not initial:
        raise ValueError("没有已封存的质量成长报告")
    revision = initial["digest"] if revised else None
    if check_only and revised and not quality_archive.read(root, baseline, dates, revision=revision):
        raise ValueError("尚未封存特别分红复核")
    LOG.info("正在核对日包、估值和公告")
    original_tape = market.load(root, protocol.END)
    tape = cash_notices.corrected(original_tape)
    if sealed.digest(tape.sources) != reviewed["study"]["coverage"]["inputDigest"]:
        raise ValueError("历史行情、估值或分配与公告校准研究不一致")
    if revised:
        tape = cash_notices.corrected(original_tape, (*cash_notices.NOTICES, *quality_review.NOTICES))
        LOG.info("逐日检查新增特别分红是否影响原组合")
        quality_review.check_control(root, baseline, tape)
    data, sources = quality_inputs.load(root, tape.days)
    if revised and initial["inputDigest"] != sealed.digest(sources):
        raise ValueError("财务来源与初算不一致")
    if align_ratios:
        from .quality_prefix import overlap
        changes = overlap(root, tape.days, align=data)
        LOG.info("仅在内存中恢复旧档市值与市盈率，须逐项通过原始档案核验 %s", changes)
    LOG.info("财务输入共 %d 期，正在逐月评分", len(sources))
    samples = quality_scores.frames(tape, data)
    del data
    counts = quality_evidence.coverage_summary([s.audit for s in samples.values()])
    LOG.info("共同有效 %d / %d，最低 %.2f%%，%d 个月覆盖不足", counts["matched"], counts["eligible"],
             counts["minimum"] * 100, counts["insufficient"])
    references = {"000300": original["study"]["index"], "510300": original["study"]["passive"], **styles["curves"]}
    out = backtest(root, tape, dates, baseline, references, samples, check_only=check_only, revised=revised)
    if revised:
        out["cashReview"] = quality_review.comparison(initial, out)
    return quality_archive.finish(root, baseline, dates, dict(out, sources=sources),
                                  check_only=check_only, revision=revision)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="沪深质量成长五年回放，独立复算全部账本")
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--verify", action="store_true", help="只读重放，核对已封存的输入、打分、原账本和统计")
    parser.add_argument("--align-ratios", action="store_true", help="仅限 --verify，检查重叠估值改回原值后是否一致")
    parser.add_argument("--cash-review", action="store_true", help="按新增两份特别分红公告另存复核报告")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    report = run(args.root, check_only=args.verify, align_ratios=args.align_ratios, revised=args.cash_review)
    print(report["digest"], report["checks"], report["summary"]["gates"])
    for rule in RULES:
        full, recent = [r["accounts"][rule]["base"] for r in report["launches"][:2]]
        print(rule, full["net"], full["drawdown"], recent["net"], report["summary"]["rolling"][rule]["base"]["wins"])
