"""Recompute a separately sealed robustness report. Requires an existing primary result."""
import argparse
import logging
from pathlib import Path

from . import analysis, cash_notices, market, replay, results, sensitivity, verify
from .protocol import END

LOG = logging.getLogger(__name__)


def compile_supplement(primary, tape, runs, study):
    raw = primary["study"]
    if raw["dates"] != study["dates"] or raw["periods"] != study["periods"]:
        raise ValueError("公告核对不可改变交易日或基准")
    original = {s["key"]: s for s in raw["strategies"]}
    changes = {}
    for strategy in study["strategies"]:
        key = strategy["key"]
        windows = {}
        for name, row in strategy["windows"].items():
            previous = original[key]["windows"][name]
            windows[name] = dict(net=row["net"], delta=row["net"] - previous["net"],
                                 pending=row["pending"], drawdown=row["drawdown"],
                                 fills=row["fills"], basisGaps=row["counts"]["basisGaps"])
        changes[key] = dict(windows=windows, dependence=sensitivity.dependence(raw, original[key]))
    return dict(version=results.NOTICE_REVIEW, originalDigest=primary["digest"], strategies=changes,
                notices=tape.sources["cashNotices"], challenge=sensitivity.challenge(tape, runs["L4"][0]))


def public(original, reviewed):
    supplement = reviewed["study"]["supplement"]
    if (supplement["originalDigest"] != original["digest"] or supplement["version"] != results.NOTICE_REVIEW
            or original["study"]["dates"] != reviewed["study"]["dates"]
            or original["study"]["periods"] != reviewed["study"]["periods"]):
        raise ValueError("事后复验与原报告不匹配")
    return dict(supplement, digest=reviewed["digest"], proof=reviewed["proof"], createdAt=reviewed["createdAt"])


def run(root):
    original = results.read(root, END, with_evidence=True)
    if not original:
        raise ValueError("请先封存原始跨年回放")
    raw = market.load(root, END)
    LOG.info("原始主账本 %s", dict(verify.reconcile(original, raw)))
    tape = cash_notices.corrected(raw)
    runs = replay.replay(tape)
    study = analysis.analyze(tape, runs)
    study["supplement"] = compile_supplement(original, tape, runs, study)
    results.save(root, END, study, tape.sources, runs, reviewed=True)
    reviewed = results.read(root, END, with_evidence=True, reviewed=True)
    LOG.info("公告校准主账本 %s", dict(verify.reconcile(reviewed, tape)))
    supplement = public(original, reviewed)
    LOG.info("校准记录 %s，原报告 %s", supplement["digest"], original["digest"])
    for key, record in supplement["strategies"].items():
        holdout = record["windows"]["holdout"]
        LOG.info("%s 留出净收益 %+.2f%%，变化 %+.3f 个百分点，待核 %d", key, holdout["net"] * 100,
                 holdout["delta"] * 100, holdout["pending"])
    return supplement


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="复核实施公告并在独立副本重放，保留原报告")
    parser.add_argument("--root", type=Path, default=Path("data"))
    logging.basicConfig(level=logging.INFO)
    run(parser.parse_args().root)
