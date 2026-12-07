"""As-of research inputs for the existing strategy desk and daily Python researcher."""
from collections import defaultdict
from datetime import datetime
import json

from . import quote_sensitivity, ridge_signal_study, signal_horizons
from .alpha_daily import get, save
from .engine import Rule, SHANGHAI


def ridge(jobs, spec, history, created, cutoff):
    digests = history.get("researchSnapshots")
    model = history.get("model", {})
    if history.get("validationMode") != "RIDGE" or not digests or not model.get("formulas") or not history.get("members"):
        return None
    digest = digests[0]
    if history["lastDay"] > cutoff.date().isoformat() or not jobs.snapshot_path(digest).exists():
        return None
    panel = jobs.read_panel(digest)
    last = max((bar.observed_at for bars in panel.values() for bar in bars), default=None)
    if last is None or last > cutoff:
        return None
    joined = {r["code"]: r["joined"] for r in history["members"]}
    budget = spec["capital"] * .32
    candidates = defaultdict(dict)
    for code, bars in panel.items():
        for at, values in ridge_signal_study.candidate_values(code, bars, joined[code], history["validationStart"], budget, model):
            candidates[at.date()][code] = ridge_signal_study.predict(model, values)
    result = signal_horizons.compare(panel, candidates, budget, slots=3, entry_clock="14:55", windows=signal_horizons.TAIL_WINDOWS)
    return dict(**result, start=history["validationStart"], end=last.date().isoformat(), knownAt=created, snapshot=digest)


def collect(jobs, db, cutoff):
    cutoff = cutoff.astimezone(SHANGHAI)
    studies = {}
    for version, raw, history, created in db.execute("""SELECT id,spec,CASE WHEN id=3 THEN history END,created FROM paper_version
            WHERE id IN (1,3) AND created<=?""", (cutoff.isoformat(),)):
        spec = json.loads(raw)
        if version == 3:
            result = ridge(jobs, spec, json.loads(history), created, cutoff)
            key = "horizons"
        elif spec["rule"].get("terms"):
            observed = quote_sensitivity.latest_inputs(db, version, cutoff)
            result = quote_sensitivity.compare(Rule.model_validate(spec["rule"]), spec["capital"], observed)
            key = "revisions"
        else:
            continue
        if result is not None:
            studies[key] = result
    return dict(asOf=cutoff.isoformat(), **studies)


def publish(root, study):
    if not (study.get("horizons") or study.get("revisions")):
        return
    directory = root / "signal-studies"
    directory.mkdir(exist_ok=True)
    stamp = datetime.fromisoformat(study["asOf"]).astimezone(SHANGHAI)
    save(directory / (stamp.strftime("%Y%m%dT%H%M%S%f") + ".json"), study)


def latest(root, day=None):
    paths = sorted((root / "signal-studies").glob("*.json"), reverse=True)
    for path in paths:
        summary = get(path)
        if day is None or summary["asOf"][:10] <= day:
            return summary
    return {}
