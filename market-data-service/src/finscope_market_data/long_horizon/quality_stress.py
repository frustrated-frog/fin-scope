"""Replay both sides after exclusions. Full, restart and rolling annual books share the parent calendar."""
import argparse
from collections import Counter
from datetime import datetime
import gzip
import json
import logging
from pathlib import Path

from ..paper import cross_experiment_archive as sealed
from . import archive, cash_notices, forward, market, protocol, quality_accounts, quality_archive, quality_attribution
from . import quality_exclusions, quality_followup, quality_inputs, quality_review, replay, results, starts
from .quality_exclusions import LISTS, ORIGINAL, PAIRS, RULES, SCREEN

VERSION = "cash-stress-v1"
LOG = logging.getLogger(__name__)


def folder(root):
    return quality_followup.folder(root) / VERSION


def identity(attribution):
    quality_exclusions.check_lists(attribution)
    return dict(version=VERSION, protocol="dc417eba", attribution=attribution["digest"])


def paired(row, baseline, keys, case):
    left, right = keys
    a = row["accounts"][left][case]
    b = (baseline if right == ORIGINAL else row)["accounts"][right][case]
    return a, b


def summarize(rows, baseline):
    launches = baseline["launches"]
    if len(rows) < 3 or [r["kind"] for r in rows] != ["full", "holdout"] + ["year"] * (len(rows) - 2):
        raise ValueError("压力测试缺少完整的现金起点")
    for row, ref in zip(rows, launches, strict=True):
        if any(row[k] != ref[k] for k in ("kind", "signal", "start", "end", "days")):
            raise ValueError("双边压力测试日期不符")
    summary = {}
    for side, keys in PAIRS.items():
        summary[side] = {}
        for case in replay.CASES:
            books = [paired(r, b, keys, case) for r, b in zip(rows, launches, strict=True)]
            years = books[2:]
            summary[side][case] = dict(
                count=len(years), wins=sum(a["net"] > b["net"] for a, b in years),
                losses=sum(a["net"] < 0 for a, _ in years), peerLosses=sum(b["net"] < 0 for _, b in years),
                pending=sum(a["pending"] > 0 or b["pending"] > 0 for a, b in books),
            )
    return summary


def read(root, baseline, revised, attribution):
    path = folder(root) / "report.json"
    if not path.exists() and not path.is_symlink():
        return None
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 1024**2:
        raise ValueError("现金流压力报告无效")
    saved = sealed.read(path, identity(attribution))
    result = saved["result"]
    rows = result["launches"]
    quality_archive.check_books(folder(root), rows, result["checks"], RULES)
    expected = revised["summary"]["coverage"]["reasons"].get("noEstimate", 0)
    if (result["summary"] != summarize(rows, baseline) or result["more"] != expected
            or not 0 <= result["vetoed"] <= expected or set(result["changed"]) != set(RULES)
            or any(count < 0 for count in result["changed"].values())):
        raise ValueError("双边压力测试汇总或样本口径有误")
    # The desktop only needs the two named starts. Every annual ledger remains sealed locally.
    return dict(result, launches=rows[:2], excluded={k: list(v) for k, v in LISTS.items()},
                digest=saved["digest"], **saved["identity"])


def unchanged(root, metrics, books, baseline, followup):
    for key, directory, ref in ((ORIGINAL, starts.folder(root, protocol.END), baseline),
                                (SCREEN, quality_followup.folder(root), followup)):
        stored = json.loads(gzip.decompress(quality_archive.proof_bytes(directory, ref["proof"])))[key]
        for case, values in ref["accounts"][key].items():
            if any(metrics[key][case][k] != v for k, v in values.items()):
                raise ValueError("未剔除的压力对照与原收益不相符")
        # Original EP stored order and position details only for the base book.
        if books[key]["base"] != stored["base"] or (key == SCREEN and books[key] != stored):
            raise ValueError("未剔除的压力对照与原始账本不同")


def evaluate(root, tape, samples, baseline, followup, *, check_only):
    columns = {code: i for i, code in enumerate(tape.codes)}
    rows, checks = [], Counter()
    for ref, parent in zip(baseline["launches"], followup["launches"], strict=True):
        first, last = tape.days.index(ref["signal"]), tape.days.index(ref["end"])
        metrics, books, _ = quality_accounts.launch(tape, samples, columns, first, last, rules=(ORIGINAL, SCREEN))
        unchanged(root, metrics, books, ref, parent)
        del metrics
        accounts, proof, counts = quality_accounts.launch(tape, samples, columns, first, last, rules=RULES)
        checks.update(counts)
        changes = quality_exclusions.differences({**proof, **books})
        if ref["kind"] == "full":
            changed = changes
        digest = quality_archive.save_in(folder(root), proof, check_only=check_only)
        del books, proof
        date_info = {k: ref[k] for k in ("kind", "signal", "start", "end", "days")}
        rows.append(dict(accounts=accounts, proof=digest, **date_info))
        if len(rows) % 10 == 0:
            LOG.info("剔除与口径复核 %d 套，%d 笔成交", checks["accounts"], checks["fills"])
    return dict(launches=rows, summary=summarize(rows, baseline), checks=dict(checks), changed=changed,
                more=sum(s.audit["more"] for s in samples.values()), vetoed=sum(s.audit["vetoed"] for s in samples.values()))


def run(root, *, check_only=False):
    baseline = forward.load_baseline(root)
    primary = results.read(root)["study"]
    dates = primary["dates"]
    initial = quality_archive.read(root, baseline, dates)
    revised = quality_review.public(root, baseline, dates, initial) if initial else None
    if not revised or "cashReview" not in revised:
        raise ValueError("需要先核对质量成长特别分红")
    followup = quality_followup.read(root, revised, baseline, dates)
    attribution = quality_attribution.read(root, baseline, revised, followup) if followup else None
    if not attribution:
        raise ValueError("需要已封存的现金流筛查与逐股归因")
    key = identity(attribution)
    if check_only and not read(root, baseline, revised, attribution):
        raise ValueError("尚未登记集中度压力结果")
    raw = market.load(root, protocol.END)
    data, sources = quality_inputs.load(root, raw.days)
    if (sealed.digest(raw.sources) != primary["coverage"]["inputDigest"]
            or sealed.digest(sources) != revised["inputDigest"]):
        raise ValueError("现金流筛查的原行情或财务版本有变")
    tape = cash_notices.corrected(raw, (*cash_notices.NOTICES, *quality_review.NOTICES))
    samples = quality_exclusions.frames(tape, data, revised, followup)
    report = evaluate(root, tape, samples, baseline, followup, check_only=check_only)
    path = folder(root) / "report.json"
    if check_only:
        if sealed.read(path, key)["result"] != report:
            raise ValueError("双边剔除重算与已存结果不符")
    else:
        quality_archive.check_books(folder(root), report["launches"], report["checks"], RULES)
        sealed.publish(path, key, datetime.now(archive.ZONE), report)
    return read(root, baseline, revised, attribution)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="按已登记名单在现金筛查和原组合中同时剔除，逐笔重排和查账")
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    output = run(args.root, check_only=args.verify)
    print(output["digest"], output["checks"])
    print(output["more"], output["vetoed"], output["changed"])
    for group in PAIRS:
        print(group, output["summary"][group]["base"])
