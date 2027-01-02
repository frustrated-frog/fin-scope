"""Recheck a failed frozen revision offline. An optional registration is always history-only."""
import json
from argparse import ArgumentParser
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from ..snapshot_store import SnapshotStore
from . import cross_job, cross_mechanism_study, cross_review_basis, cross_revision
from .alpha_daily import save
from .cross_panel import CrossPanel
from .cross_protocol import DynamicProgram
from .cross_universe import DatedSelection
from .engine import SHANGHAI
from .lab import PaperLab
from .python_runtime import PythonStrategy, image_id


def source(db, job):
    record = db.execute("""SELECT request FROM paper_job WHERE id=? AND state='FAILED'
                         AND auto_key GLOB 'daily-mechanism-revision:*'""", (job,)).fetchone()
    if not record:
        raise ValueError("仅支持复验失败的自动五分钟迭代")
    request = json.loads(record[0])
    if not request.get("mechanismRevision") or len(request.get("programs", [])) != 1:
        raise ValueError("未冻结五分钟迭代代码")
    return {**request, "researchOnly": True, "autoStart": False, "fillRaw": False,
            "origin": f"失败迭代 #{job} 独立复验", "replayOf": job,
            "failedDigest": sha256(record[0].encode()).hexdigest()}


def archive_gaps(root, request, gaps):
    folder = root / "strategy-trials" / "runs"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(SHANGHAI).isoformat()
    job = request["replayOf"]
    path = folder / f"revision-gaps-{job}-{stamp.replace(':', '')}.json"
    save(path, {
        "created": stamp, "job": job, "failedDigest": request["failedDigest"],
        "parent": request["dynamicParent"]["job"], "parentDigest": request["mechanismRevision"]["digest"],
        "researchThrough": request["researchDate"], "gaps": gaps,
    })
    return path


def evaluate(lab, job, *, record_gaps=False, review_basis=None, fill=False):
    with lab.db() as db:
        request = source(db, job)
    candidate = DynamicProgram.model_validate(request["programs"][0])
    image = image_id()
    parent = cross_revision.verify_parent(lab.jobs, request, image, candidate)
    base = request["dynamicParent"]
    root = lab.path.parent
    panel = CrossPanel(root, lab.index_store, request["researchStart"], request["researchDate"])
    selection = DatedSelection(root, candidate.screen, "MARKET_DAILY")
    with PythonStrategy(candidate.code, image) as runtime, PythonStrategy(base["program"]["code"], image) as control:
        dev, hold, execution, validation = cross_revision.replay(
            panel, candidate, runtime, control, {**request, "fillRaw": fill}, selection, parent=parent)
    row = candidate.model_dump(mode="json", exclude={"code"})
    row.update(development=dev, holdout=hold, execution=execution, validation=validation, versions=[],
               portfolioAware=True, funding=request["funding"], source=request["researchSource"].get("url"),
               selection=cross_job.selection_record(panel, candidate, selection, dev, hold),
               revisionOf={"job": base["job"], "through": base["through"], "trigger": request["revisionTrigger"],
                           "comparison": request["direction"]["comparison"]})
    try:
        if review_basis is not None:
            cross_review_basis.reconcile(root, panel, parent, row, request, review_basis)
        cross_revision.audit(parent, row, request)
    except cross_revision.IncompleteRevision as error:
        if record_gaps:
            path = archive_gaps(root, request, error.gaps)
            print(f"未登记研究，缺口清单见 {path}")
        raise
    change = validation["revision"]["comparison"]["holdout"]
    drift = sum(len(v) for v in validation.get("adjustedReviewChanges", {}).values())
    basis = validation.get("reviewBasis")
    note = (f"事后观察按 {basis['anchor']} 的复权基准重算，原交易归因逐项一致。" if basis
            else f"事后复权涨跌幅有 {drift} 组细微差异。")
    row.update(tierReasons=["独立复验已使用的区间，仅归档历史，不开模拟账户"],
               review=f"失败任务 #{job} 的冻结版本与原研究 #{base['job']} 对照。"
                      f"留出段目标差异 {change['changed']} 日，扣费收益差 {change['net']*100:+.4f} 个百分点。"
                      f"原主策略委托和净值复现，{note}区间已复用。")
    return request, {"asOf": request["researchDate"], "image": image,
                     "funding": {candidate.family: request["funding"]}, "studies": {candidate.family: row}}


def register(lab, request, result):
    job = request["replayOf"]
    key = f"verified-replay:{job}:{request['failedDigest']}"
    study = result["studies"].get(request["programs"][0]["family"], {})
    if "reviewBasis" in study.get("validation", {}):
        # Re-read quotes before acquiring the write lock. Both frozen jobs are checked again inside it.
        with lab.db() as db:
            parent = cross_revision.parent_record(db, request["dynamicParent"]["job"])
            if source(db, job) != request or not parent or parent[2] != request["mechanismRevision"]:
                raise ValueError("原任务或原研究在复验期间发生变化")
        root = lab.path.parent
        panel = cross_review_basis.review_quotes(lab.index_store, study, request)
        cross_review_basis.verify_evidence(root, panel, parent[1], study, request)
    with lab.db() as db:
        lab.jobs.schema(db)
        db.execute("BEGIN IMMEDIATE")
        if source(db, job) != request:
            raise ValueError("复验期间原任务发生变化")
        parent = cross_revision.parent_record(db, request["dynamicParent"]["job"])
        candidate = request["programs"][0]
        if (not parent or parent[2] != request["mechanismRevision"] or result["image"] != parent[2]["image"]
                or result["asOf"] != request["researchDate"] or set(result["studies"]) != {candidate["family"]}):
            raise ValueError("原研究或复验条件发生变化")
        row = result["studies"][candidate["family"]]
        if row["versions"] or row.get("paperTier") or row["funding"] != request["funding"]:
            raise ValueError("复验只允许登记同本金的历史记录")
        cross_revision.verify_comparison(parent[1], row)
        found = db.execute("SELECT id FROM paper_job WHERE auto_key=?", (key,)).fetchone()
        if found:
            return found[0]
        created = datetime.now(SHANGHAI).isoformat()
        new = db.execute("""INSERT INTO paper_job(state,request,created,auto_key,log) VALUES('DONE',?,?,?,?)""",
                         (cross_job.encoded(request), created, key, cross_job.encoded([row["review"]]))).lastrowid
        cross_job.save(db, new, result)
        return new


def main():
    parser = ArgumentParser(description="独立复验失败的五分钟迭代，不覆盖原任务")
    parser.add_argument("--job", type=int, required=True)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--register", action="store_true", help="同时登记为只读历史研究")
    parser.add_argument("--fill", action="store_true", help="按复验过程中新出现的持仓补查原始开盘价、停牌和权益")
    basis = parser.add_mutually_exclusive_group()
    basis.add_argument("--capture-review-basis", action="store_true", help="补查并冻结事后归因差异涉及的复权系数")
    basis.add_argument("--review-basis", metavar="SHA256", help="用已冻结的系数复算事后观察")
    args = parser.parse_args()
    lab = PaperLab(args.data_dir / "paper-trading.db", None,
                   index_store=SnapshotStore(args.data_dir / "market-data-snapshots.db", read_only=True))
    try:
        ref = cross_review_basis.CAPTURE if args.capture_review_basis else args.review_basis
        request, result = evaluate(lab, args.job, record_gaps=True, review_basis=ref, fill=args.fill)
    except (cross_revision.IncompleteRevision, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(cross_mechanism_study.archive(args.data_dir, request, result))
    study = next(iter(result["studies"].values()))
    print(study["review"])
    if evidence := study["validation"].get("reviewBasis"):
        print("复权核验摘要", evidence["digest"])
    if args.register:
        print("研究编号", register(lab, request, result))


if __name__ == "__main__":
    main()
