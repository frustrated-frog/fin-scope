"""Bounded, read-only view of a sealed experiment and its first forward window."""

import json
from datetime import datetime

from . import cross_diagnosis_books as books
from . import cross_diagnosis_forward as forward
from . import cross_diagnosis_plan as plan
from . import cross_diagnosis_trial as trial
from . import cross_experiment_archive as archive
from .cross_decay import DATA_ERRORS


def attempts(directory, identity, cutoff):
    failures = []
    for path in directory.glob("blocked-*.json"):
        record = archive.read(path, identity)
        if not record or path.name != "blocked-" + archive.digest(record["result"]) + ".json":
            raise ValueError("实验中断档案无法核验")
        if datetime.fromisoformat(record["createdAt"]) <= cutoff:
            failures.append(record)
    if not failures:
        return {}
    latest = max(failures, key=lambda item: datetime.fromisoformat(item["createdAt"]))
    failed = latest["result"]
    issues = {}
    for phase, gaps in failed.get("gaps", {}).items():
        missing = sorted((day, code) for code, days in (gaps["openingGaps"] or {}).items() for day in days)
        issues[phase] = {
            "openings": len(missing),
            "unresolved": len(gaps["unresolved"] or []),
            "examples": [{"day": d, "code": c} for d, c in missing[:3]],
        }
    return {
        "verifiedAt": latest["createdAt"],
        "reason": failed["reason"],
        "attempts": len(failures),
        "gaps": issues,
        "phases": failed.get("phases", {}),
        "reranked": failed.get("reranked", 0),
    }


def summary(db, lab, job, family, source, cutoff):
    entry = db.execute("SELECT request->>'$.diagnosisTrial.parent' FROM paper_job WHERE id=?", (job,)).fetchone()
    parent = entry[0] if entry and entry[0] is not None else job
    if type(parent) is not int:
        raise ValueError("实验来源无效")
    directory = plan.folder(lab.path.parent, parent)
    if not (directory / "plan.json").is_file():
        if parent != job:
            raise ValueError("实验方案缺失")
        return None
    prior = plan.parent(db, parent)
    identity = prior[0]
    sealed = archive.read(directory / "plan.json", identity)
    if (
        identity["family"] != family
        or identity["source"] != source
        or datetime.fromisoformat(sealed["createdAt"]) > cutoff
    ):
        raise ValueError("实验方案与当前研究不匹配")
    frozen = sealed["result"]
    result = {
        "parent": parent,
        "candidate": frozen["candidate"]["name"],
        "frozenAt": sealed["createdAt"],
        "through": frozen["through"],
        "capital": frozen["capital"],
        "window": frozen["window"],
        "criterion": frozen["criterion"],
        "metric": frozen["plan"]["metric"],
        "fingerprint": sealed["digest"][:12],
        "diagnosis": frozen["plan"]["basis"]["diagnosis"],
    }
    lock = {"plan": sealed["digest"]}
    history = archive.read(directory / "history.json", lock)
    registration = db.execute(
        """
        SELECT j.id, j.request, w.result FROM paper_job j JOIN paper_walk_result w ON w.job=j.id
        WHERE j.state='DONE' AND j.auto_key=? AND j.created<=?
    """,
        (books.key(parent), cutoff.isoformat()),
    ).fetchone()
    if job != parent and (not registration or registration[0] != job):
        raise ValueError("实验版本与登记记录不匹配")
    if not history or datetime.fromisoformat(history["createdAt"]) > cutoff:
        if registration:
            raise ValueError("前向模拟缺少可核验的历史档案")
        return {**result, **attempts(directory, lock, cutoff)}
    row = history["result"]
    trial.validate(prior[2], row)
    execution = row.get("dailyExecution") or row["execution"]
    result.update(
        verifiedAt=history["createdAt"],
        reranked=len(row.get("frozenScreen", {}).get("reranked", [])),
        reasons=row["tierReasons"],
        eligible=bool(row["paperTier"]),
        phases={
            p: trial.comparison(execution[p], row["revisionEffect"][p], row["revisionTest"][p])
            for p in trial.PHASES
        },
    )
    if registration:
        child, request, raw = registration
        actual = json.loads(request)
        saved = json.loads(raw)["studies"][family]
        if actual != books.contract(prior, sealed, history) or {**saved, "versions": []} != row:
            raise ValueError("模拟版本与已核验的实验不匹配")
        result["job"] = child
        result["versions"] = [v["id"] for v in sorted(saved["versions"], key=lambda leg: leg["control"])]
        result["forward"] = forward.observe(db, lab.index_store, child, saved, actual["diagnosisTrial"], cutoff)
    return result


def report(db, lab, job, family, source, cutoff):
    try:
        return summary(db, lab, job, family, source, cutoff)
    except (*DATA_ERRORS, ValueError):
        return {"reason": "单规则实验档案、原版或配对版本校验失败，已暂停展示结果"}
