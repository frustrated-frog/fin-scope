"""Bounded views and commands for personal research. All identifiers are private to this lab."""
import json
from datetime import datetime

from . import (
    cross_job,
    cross_revision,
    personal_cost_forward,
    personal_costs,
    personal_feedback,
    personal_jobs,
    personal_portfolio,
    personal_profile,
    personal_rights,
)
from .cross_execution import ArchivedTape
from .engine import COMMISSION_RATE, MIN_COMMISSION, SELL_TAX, SHANGHAI, SLIPPAGE


def available(path):
    if not path.is_file():
        return []
    with ArchivedTape.read(path) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='paper_job'").fetchone():
            return []
        rows = db.execute("""SELECT id,json_extract(request,'$.programs[0].name'),
            json_extract(request,'$.researchSource.id'),json_extract(request,'$.researchDate')
            FROM paper_job WHERE state='DONE' AND auto_key GLOB 'daily-candidate:*'
            ORDER BY id DESC LIMIT 80""")
        return [{"id": i, "name": name, "end": end} for i, name, key, end in rows if key in cross_revision.INPUTS]


def report(raw):
    row = next(iter(json.loads(raw)["studies"].values()))
    summary = {k: row[k] for k in ("name", "hypothesis", "adaptation", "controlDescription", "falsifier",
                                  "tierReasons", "paperTier", "versions")}
    audit = row["personalAudit"]
    for phase in cross_revision.PHASES:
        sample = row["execution"][phase]
        values = [a for d, a in audit.items() if sample["start"] <= d <= sample["end"]]
        block = {k: sample[k] for k in ("start", "end", "days", "benchmark", "strategy", "control")}
        block["series"] = cross_job.return_series(sample)
        block["costs"] = {arm: personal_costs.historical(sample, arm == "control") for arm in ("strategy", "control")}
        if row["validation"].get("costStudy"):
            block["experiment"] = dict(row["validation"]["costStudy"][phase],
                                       decisions=sample.get("lotDecisions", [[], []])[0])
        block["audit"] = {k: sum(a[k] for a in values) for k in ("observed", "permitted", "eligible")}
        block["reference"] = row["validation"].get("reference", {}).get(phase)
        summary[phase] = block
    return summary


def account(db, row, root, current):
    book = json.loads(row["book"])
    item = {k: book.get(k) for k in ("cash", "equity", "fills", "fees", "last", "crossPlan", "crossTargets",
                                      "stale", "members", "profileRevision", "crossBenchmark")}
    if "costTrial" in book:
        item["costTrial"] = {k: book["costTrial"][k] for k in ("parent", "firstDay", "threshold")}
    item["capital"] = book["personalProfile"]["capital"]
    item["positions"] = {code: sum(q for _, q in p["lots"]) for code, p in book["positions"].items()}
    item.update(id=row["id"], status=row["status"], job=row["job"], control=bool(row["control"]),
                started=row["started"], lifecycle=row["lifecycle"])
    if item["members"]:
        item["settings"] = book["personalProfile"]
        if item["profileRevision"] == current:
            item["preview"] = personal_portfolio.preview(root, book)
        recent = db.execute("SELECT point FROM paper_point WHERE id=? ORDER BY at DESC LIMIT 40", (row["id"],))
        item["points"] = [{k: p.get(k) for k in ("at", "equity", "cash", "benchmark", "events", "stale",
                                                  "unresolvedActions")} for p in (json.loads(r[0]) for r in recent)]
        personal_rights.reconcile(db, row["id"], item["points"])
    return item


def snapshot(lab, selected=None, now=None):
    now = now or datetime.now(SHANGHAI)
    with lab.db() as db:
        lab.jobs.schema(db)
        db.execute("BEGIN")
        revision, settings = personal_profile.current(db)
        reports = personal_feedback.reviews(db, revision, lab.index_store, now)
        brief = personal_jobs.direction(db, revision, reports)
        rows = db.execute("""SELECT id,state,created,json_extract(log,'$[#-1]') message,
            json_extract(request,'$.personalStudy') kind,json_extract(request,'$.revision') revision,
            json_extract(request,'$.parent') parent,json_extract(request,'$.programs[0].name') name,
            json_extract(request,'$.researchDate') day,json_extract(request,'$.profile') profile,
            json_extract(request,'$.feedback') feedback,json_extract(request,'$.costParent') costParent
            FROM paper_job WHERE id IN (SELECT id FROM paper_job ORDER BY id DESC LIMIT 40) OR id=?
            ORDER BY id DESC""", (selected,))
        jobs = [dict(r, profile=json.loads(r["profile"]), feedback=json.loads(r["feedback"]) if r["feedback"] else None)
                for r in rows]
        if not selected and jobs:
            selected = jobs[0]["id"]
        raw = db.execute("SELECT result FROM paper_walk_result WHERE job=?", (selected,)).fetchone()
        study = report(raw[0]) if raw else None
        if study and study["holdout"].get("experiment"):
            pair = personal_cost_forward.versions(db, selected)
            study["versions"] = pair
            study["tierReasons"] = study["tierReasons"][:1]
            if pair:
                study["paperTier"] = "EXPLORATORY"
                study["tierReasons"].append("独立前向成本实验，不参与统一组合")
        accounts = [account(db, row, lab.path.parent, revision) for row in db.execute("""SELECT a.*,t.job,t.control FROM paper_account a
            LEFT JOIN paper_simulation_tier t ON t.version=a.id
            WHERE json_extract(a.book,'$.profileRevision')=? OR t.job=? OR a.id IN (
                SELECT id FROM paper_account WHERE json_type(book,'$.members')='array' ORDER BY id DESC LIMIT 10)
            ORDER BY a.id""", (revision, selected))]
    codes = {v["code"] for r in reports for v in r.get("main", {}).get("losers", [])}
    for report_row in reports:
        experiment = report_row.get("experiment", {})
        codes.update(s["code"] for s in experiment.get("stocks", []))
        codes.update(d["code"] for d in experiment.get("decisions", []))
    if study:
        for phase in cross_revision.PHASES:
            block = study[phase]
            codes.update(d["code"] for d in block.get("experiment", {}).get("decisions", []))
            for leg in block["costs"].values():
                if (leg.get("concentration") or {}).get("code"):
                    codes.add(leg["concentration"]["code"])
    codes = sorted(codes | {c for a in accounts for c in (a["crossTargets"] or {}).keys() | a["positions"].keys()})
    return {"revision": revision, "profile": settings.model_dump(), "available": available(lab.source_path),
            "validation": {"reports": reports, "through": personal_feedback.cutoff(now), "window": personal_feedback.WINDOW,
                           "block": personal_feedback.BLOCK, "next": brief},
            "jobs": jobs, "accounts": accounts, "study": study, "selected": selected, "codes": codes,
            "costs": {"commission": COMMISSION_RATE, "minimum": MIN_COMMISSION, "sellTax": SELL_TAX,
                      "slippage": SLIPPAGE}}


def handle(lab, query, now):
    cmd = query.personal
    if query.mode == "personalTrial":
        from .cross_trial_report import report as trial
        return trial(lab, query.researchJob, query.trialPhase, query.trialSource)
    if not cmd:
        return snapshot(lab, query.researchJob, now)
    if cmd.operation == "SAVE":
        if cmd.settings is None:
            raise ValueError("缺少个人画像")
        return {"revision": personal_profile.save(lab, cmd.revision, cmd.settings)}
    if cmd.operation == "START_COST":
        return personal_cost_forward.start(lab, cmd.revision, query.researchJob, now)
    if cmd.operation == "BLEND":
        return {"id": personal_portfolio.configure(lab, cmd.revision, query.accountIds, now)}
    if cmd.operation == "RETRY":
        return lab.jobs.retry(query.researchJob)
    return personal_jobs.enqueue(lab, cmd.revision, cmd.operation, now, query.researchJob)
