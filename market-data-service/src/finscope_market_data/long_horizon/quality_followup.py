"""Post-selection coverage investigation. No modification of the original quality archive."""
import argparse
from collections import Counter
from datetime import datetime
import gzip
import json
import logging
from pathlib import Path

from ..paper import cross_experiment_archive as sealed
from . import archive, cash_notices, forward, market, protocol, quality_accounts, quality_archive, quality_evidence
from . import quality_inputs, quality_order, quality_review, results, starts, statistics, style_funds
from .quality_order import PAIRS, RULES
from .quality_scores import ORIGINAL, PRIMARY

VERSION = "quality-order-v1"
LOG = logging.getLogger(__name__)


def folder(root):
    return quality_archive.folder(root, revised=True) / VERSION


def identity(revised):
    return dict(version=VERSION, protocol="f3f67481", parent=revised["digest"])


def validate(root, report, revised, baseline, dates):
    rows = report["launches"]
    checks = report["checks"]
    quality_archive.check_books(folder(root), rows, checks, RULES)
    for row, parent in zip(rows, revised["launches"], strict=True):
        if any(row[k] != parent[k] for k in ("signal", "start", "end", "kind", "days")):
            raise ValueError("缺数对照日期与主研究不符")
    if [s["day"] for s in report["signals"]] != [s["day"] for s in revised["signals"]]:
        raise ValueError("缺数对照的评分日期不完整")
    for key in (*RULES, PRIMARY, ORIGINAL):
        if sum(report["excluded"][key].values()) != report["selections"][key]["missing"]:
            raise ValueError("缺数席次归因不平")
    for key in RULES:
        curve = report["curves"][key]
        base = rows[0]["accounts"][key]["base"]
        if (len(curve) != len(dates) or curve[0] != protocol.CAPITAL
                or statistics.change(curve, 0, -1) != base["net"] or statistics.drawdown(curve) != base["drawdown"]):
            raise ValueError("缺数对照净值与账户不符")
    if (report["rolling"] != quality_evidence.rolling(rows[2:], baseline["launches"][2:], rules=RULES)
            or set(report["comparison"]["tests"]) != {f"{k}-{ref}" for k, ref in PAIRS}):
        raise ValueError("缺数对照统计或比较组不符")


def read(root, revised, baseline, dates):
    path = folder(root) / "report.json"
    if not path.exists() and not path.is_symlink():
        return None
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 2 * 1024**2:
        raise ValueError("缺数对照档案无效")
    item = sealed.read(path, identity(revised))
    validate(root, item["result"], revised, baseline, dates)
    return dict(item["result"], **item["identity"], digest=item["digest"])


def choices(root, samples, data, books, revised, baseline):
    raw = quality_archive.proof_bytes(quality_archive.folder(root, revised=True), revised["launches"][0]["proof"])
    paths = {k: books[k]["base"] for k in RULES}
    paths[PRIMARY] = json.loads(gzip.decompress(raw))[PRIMARY]["base"]
    paths[ORIGINAL] = quality_archive.baseline_path(root, baseline["launches"][0])
    selection = quality_evidence.selections(samples, paths, rules=(*RULES, PRIMARY))
    criteria = ("missing", "changed", "total")
    for key in (PRIMARY, ORIGINAL):
        if any(selection[key][name] != revised["selections"][key][name] for name in criteria):
            raise ValueError("缺数对照与既有席位不一致")
    days = [s["day"] for s in revised["signals"]]
    return selection, quality_order.excluded_targets(samples, days, paths, data)


def evaluate(root, tape, revised, baseline, dates, nav, data, *, check_only):
    samples = quality_order.frames(tape, data, revised["signals"])
    columns = {code: i for i, code in enumerate(tape.codes)}
    offset = tape.days.index(protocol.FIRST_SIGNAL)
    if list(tape.days[offset:]) != dates:
        raise ValueError("缺数对照交易日不符")
    rows, checks, curves = [], Counter(), {}
    for kind, a, b in starts.launches(dates):
        accounts, books, audit = quality_accounts.launch(tape, samples, columns, offset+a, offset+b, rules=RULES)
        checks.update(audit)
        if kind == "full":
            selection, excluded = choices(root, samples, data, books, revised, baseline)
            for k in RULES:
                book = books[k]["base"]
                curves[k] = [book["capital"], *(r["equity"] for r in book["curve"])]
        proof = quality_archive.save_in(folder(root), books, check_only=check_only)
        del books
        rows.append(dict(kind=kind, signal=dates[a], start=dates[a+1], end=dates[b], days=b-a,
                         accounts=accounts, proof=proof))
        if len(rows) % 10 == 0:
            LOG.info("已查 %d 套账户，%d 笔成交", checks["accounts"], checks["fills"])
    records = [s.audit for s in samples.values()]
    all_curves = {**curves, **nav}
    return dict(selections=selection, excluded=excluded, signals=records, curves=curves, checks=dict(checks),
                launches=rows, rolling=quality_evidence.rolling(rows[2:], baseline["launches"][2:], rules=RULES),
                years=quality_evidence.yearly(dates, all_curves),
                comparison=quality_evidence.compare(dates, all_curves, records, family=PAIRS))


def run(root, *, check_only=False):
    baseline = forward.load_baseline(root)
    primary = results.read(root)
    dates = primary["study"]["dates"]
    initial = quality_archive.read(root, baseline, dates)
    if not initial:
        raise ValueError("需要质量成长初算")
    revised = quality_review.public(root, baseline, dates, initial)
    if "cashReview" not in revised:
        raise ValueError("需要先核对特别分红")
    if check_only and not read(root, revised, baseline, dates):
        raise ValueError("尚未登记缺数对照")
    LOG.info("正在核查旧报表、估值与价格版本")
    raw = market.load(root, protocol.END)
    if sealed.digest(raw.sources) != primary["study"]["coverage"]["inputDigest"]:
        raise ValueError("原日包或估值不符")
    tape = cash_notices.corrected(raw, (*cash_notices.NOTICES, *quality_review.NOTICES))
    data, sources = quality_inputs.load(root, tape.days)
    if sealed.digest(sources) != revised["inputDigest"]:
        raise ValueError("财报截面与原研究不符")
    nav = {k: revised["curves"][k] for k in (PRIMARY, ORIGINAL)}
    nav.update(style_funds.read(root, protocol.END, primary)["curves"])
    nav.update({"000300": primary["study"]["index"], "510300": primary["study"]["passive"]})
    report = evaluate(root, tape, revised, baseline, dates, nav, data, check_only=check_only)
    validate(root, report, revised, baseline, dates)
    path = folder(root) / "report.json"
    if check_only:
        if sealed.read(path, identity(revised))["result"] != report:
            raise ValueError("缺数对照重新计算与归档不一致")
    else:
        sealed.publish(path, identity(revised), datetime.now(archive.ZONE), report)
    return read(root, revised, baseline, dates)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="缺少可比财报的股票保留原始序位，另验经营现金风险筛查")
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    result = run(args.root, check_only=args.verify)
    print(result["digest"], result["checks"])
    for key in RULES:
        print(key, result["launches"][0]["accounts"][key]["base"], result["selections"][key])
