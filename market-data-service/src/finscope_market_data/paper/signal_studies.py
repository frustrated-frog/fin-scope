"""As-of research inputs for the existing strategy desk and daily Python researcher."""
from collections import defaultdict
from datetime import datetime
import json

from . import quote_sensitivity, ridge_signal_study, signal_horizons, signal_portfolios
from .alpha_daily import get, save
from .cross_targets import lot
from .engine import MIN_COMMISSION, Rule, SHANGHAI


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
    affordable = defaultdict(dict)
    for code, bars in panel.items():
        prices = {bar.observed_at: bar.close for bar in bars}
        for at, values in ridge_signal_study.candidate_values(code, bars, joined[code], history["validationStart"], None, model):
            score = ridge_signal_study.predict(model, values)
            candidates[at.date()][code] = score
            if prices[at] * lot(code) + MIN_COMMISSION <= budget:
                affordable[at.date()][code] = score
    result = signal_horizons.compare(panel, affordable, budget, slots=3, entry_clock="14:55", windows=signal_horizons.TAIL_WINDOWS)
    portfolios = signal_portfolios.compare(panel, candidates, signal_portfolios.PortfolioStudy(factor="Ridge"))
    return dict(**result, portfolios=portfolios, start=history["validationStart"], end=last.date().isoformat(), knownAt=created, snapshot=digest)


def collect(jobs, db, cutoff):
    cutoff = cutoff.astimezone(SHANGHAI)
    records = []
    versions = db.execute("""SELECT id,spec,CASE WHEN json_extract(history,'$.validationMode')='RIDGE'
            THEN history END,created FROM paper_version WHERE created<=? AND
            (json_type(spec,'$.rule.terms')='array' OR json_extract(history,'$.validationMode')='RIDGE')
            ORDER BY id""", (cutoff.isoformat(),))
    for version, raw, history, created in versions:
        spec = json.loads(raw)
        if history is not None:
            result = ridge(jobs, spec, json.loads(history), created, cutoff)
            field = "horizons"
        else:
            result = quote_sensitivity.study(db, version, Rule.model_validate(spec["rule"]), spec["capital"], cutoff)
            field = "revisions"
        if result is not None:
            records.append(dict(version=version, title=spec["rule"]["name"], kind=field, result=result))
    return dict(asOf=cutoff.isoformat(), records=records)


def records(study):
    if "records" in study:
        return study["records"]
    # Archived reports predate version metadata.
    return [dict(version=v, kind=k, result=study[k]) for k, v in (("horizons", 3), ("revisions", 1)) if study.get(k)]


def publish(root, study):
    if not records(study):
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


def research_notes(root, study):
    """Small searchable records for the existing researcher memory, with an availability cutoff."""
    notes = []
    for record in records(study):
        item = record["result"]
        key = record["kind"]
        title = record.get("title", key)
        note = dict(id=f"local-{key}-{record['version']}", kind="本地实验", title=title,
                    start=item["start"], end=item["end"], knownAt=study["asOf"])
        if key == "horizons":
            note.update(idea="尾盘排名、持有期限、整手配置与资金占用",
                        horizons=[dict(label=r["label"], **r["common"]) for r in item["rows"]])
            portfolio = item.get("portfolios", {})
            note["allocationPairs"] = [{k: v for k, v in pair.items() if k != "stocks"}
                                       for pair in portfolio.get("pairs", [])]
            note["portfolios"] = [{k: r[k] for k in ("capital", "count", "hold", "method", "pooled", "net", "fees",
                                                     "fills", "drawdown", "turnover")}
                                  for r in portfolio.get("arms", [])]
        else:
            note.update(idea="盘中量价、行情修订与实际成交差异", changedBuys=item["changedBuys"],
                        changedFills=item["changedFills"], replay=item.get("accountReplay"))
        notes.append(note)
    cutoff = datetime.fromisoformat(study["asOf"])
    for key, title in (("A06", "流动性反转、入场与早盘价格修复"), ("QUALITY", "价值、ROE 与营收增长"),
                       ("QUALITY-ROE", "盈利能力与行业市值配平")):
        path = root / f"existing-strategy-{key}-study.json"
        if not path.is_file():
            continue
        data = get(path)
        # Older archives have no publication clock; only reuse them after their last modification.
        known = datetime.fromisoformat(data["knownAt"]) if data.get("knownAt") else datetime.fromtimestamp(path.stat().st_mtime, SHANGHAI)
        if known > cutoff or data["end"] > cutoff.date().isoformat():
            continue
        if key == "A06":
            metrics = dict(net=data["net"], earlyTiming=data.get("earlyTiming"), morningExits={
                stage: {name: {k: r.get(k) for k in ("net", "excess", "dd", "fees", "fills")}
                        for name, r in phase["results"].items()} for stage, phase in data.get("morningExits", {}).items()})
        elif key == "QUALITY":
            metrics = {name: {k: arm["strategy"].get(k) for k in ("net", "fees", "fills", "unresolvedActionDays")}
                       for name, arm in data["arms"].items()}
        else:
            metrics = {mode: {name: {k: arm.get(k) for k in ("net", "fees", "fills", "unresolvedActionDays")}
                              for name, arm in arms.items()} for mode, arms in data["results"].items()}
        notes.append(dict(id="local-"+key, kind="本地实验", title=title, idea=title,
                          start=data["start"], end=data["end"], knownAt=known.isoformat(), metrics=metrics))
    return notes
