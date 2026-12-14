"""Bounded desk projections and development-only evidence from independent trial archives."""
from collections import defaultdict
import json

from . import cross_contributions
from .alpha_daily import get
from .cross_comparison import fingerprint
from .cross_execution import ArchivedTape


def path_for(root, job):
    return root / "strategy-trials" / f"trial-{int(job)}.json"


def read(root, job, program, capital, through):
    try:
        data = get(path_for(root, job))
    except (OSError, ValueError) as error:
        raise ValueError("复盘档案无法读取，请重跑") from error
    if (not isinstance(data, dict) or data.get("job") != job or data.get("capital") != capital
            or data.get("asOf") != through or data.get("fingerprint") != fingerprint(program)
            or not data.get("created") or not data.get("phases")):
        raise ValueError("交易复盘与研究编号、策略、本金或截止日不一致，请重跑")
    return data


def development_reference(root, parent, cutoff):
    try:
        data = read(root, parent["job"], parent["program"], parent["capital"], parent["through"])
        if data["created"] >= cutoff.isoformat():
            return None
        sample = data["phases"]["development"]
        rows = []
        for arm in sample["minute"]:
            if arm["reason"]:
                continue
            review = arm["review"]
            rows.append(dict(rule=arm["label"], description=arm["description"],
                             **{k: arm["metrics"][k] for k in ("net", "fees", "fills", "maximumDrawdown")},
                             **{k: review[k] for k in ("closed", "closedNet", "openNet", "giveback",
                                                        "unallocated", "lossFromEntry", "turnedLoss")}))
        if rows:
            return dict(start=sample["days"][0], end=sample["days"][-1], rows=rows)
    except (KeyError, TypeError, ValueError, OSError, IndexError):
        return None
    return None


def windows(days, nav, base, benchmark):
    # A fixed rule's realized returns on a continuous account. Never optimize over these overlapping windows.
    rows = []
    for end in range(9, len(days), 5):
        start = end - 9
        def change(series):
            return series[end] / (series[start - 1] if start else 1.) - 1
        rows.append(dict(start=days[start], end=days[end], net=change(nav), original=change(base),
                         benchmark=change(benchmark)))
    return rows


def fills_by_day(orders):
    fills = defaultdict(list)
    for e in orders:
        if e["action"] == "成交":
            fills[e["at"][:10]].append((e["code"], e["side"], e["price"], e["quantity"], e["fee"]))
    return fills


def historical(sample, source):
    rows = []
    base = sample[source][0]
    original = fills_by_day(base["orders"])
    for arm in sample[source]:
        row = {k: arm[k] for k in ("label", "rule", "description", "reason")}
        if arm["reason"]:
            rows.append(dict(row, gaps=arm["gaps"][:5]))
            continue
        row.update(**{k: arm["metrics"][k] for k in ("net", "fees", "fills", "maximumDrawdown", "meanExposure")})
        if not base["reason"]:
            actual = fills_by_day(arm["orders"])
            row["changes"] = [d for d in sample["days"] if actual.get(d) != original.get(d)]
            row["windows"] = windows(sample["days"], arm["series"], base["series"], sample["benchmark"])
        row["series"] = arm["series"]
        row["review"] = {k: v for k, v in arm["review"].items() if k != "worst"}
        rows.append(row)
    return dict(days=sample["days"], benchmark=sample["benchmark"], rows=rows,
                originalUnresolved=sample["originalUnresolved"])


def forward(db, versions, capital):
    rows = []
    for version in sorted(versions, key=lambda v: v["control"]):
        if version["capital"] != capital:
            raise ValueError("模拟账户本金与回测不一致")
        points = [json.loads(raw) for raw, in db.execute(
            "SELECT point FROM paper_point WHERE id=? ORDER BY at LIMIT 2001", (version["id"],))]
        if len(points) > 2000:
            raise ValueError("超过单账户复盘上限，请按研究期拆分")
        closes = [p for p in points if p["at"][11:16] == "15:00"]
        label = ("对照" if version["control"] else "主账户") + f" #{version['id']}"
        review = cross_contributions.trade_review(points, capital, detail=True)
        if review.get("reason"):
            rows.append(dict(label=label, rule=str(version["id"]), reason=review["reason"]))
            continue
        rows.append(dict(label=label, rule=str(version["id"]), reason=None, review=review,
                         start=closes[0]["at"][:10], end=closes[-1]["at"][:10],
                         net=closes[-1]["equity"] / capital - 1, benchmark=closes[-1]["benchmark"] / capital - 1))
    return rows


def report(lab, job, phase, source):
    if not job:
        raise ValueError("请选择已复盘的研究")
    with ArchivedTape.read(lab.path) as db:
        db.execute("BEGIN")
        record = db.execute("""SELECT j.request,w.result FROM paper_job j JOIN paper_walk_result w ON w.job=j.id
                             WHERE j.id=? AND j.state='DONE'""", (job,)).fetchone()
        if not record:
            raise ValueError("研究不存在或未完成")
        request, result = map(json.loads, record)
        if not request.get("portfolioAware") or len(request.get("programs", [])) != 1:
            raise ValueError("需要一套已归档的持仓策略")
        program = request["programs"][0]
        study = result["studies"][program["family"]]
        capital = request["capital"]
        data = read(lab.path.parent, job, program, capital, request["researchDate"])
        if source == "forward":
            payload = dict(rows=forward(db, study["versions"], capital))
        else:
            payload = historical(data["phases"][phase], source)
    codes = {t["code"] for r in payload["rows"] for t in r.get("review", {}).get("trades", [])}
    codes.update(s["alternative"] for r in payload["rows"] for s in r.get("review", {}).get("switches", []))
    names = {c: study["selection"]["names"][c] for c in codes if c in study["selection"]["names"]}
    return dict(job=job, capital=capital, created=data["created"], names=names, **payload)
