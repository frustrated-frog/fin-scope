"""Bounded desk projections and development-only evidence from independent trial archives."""
from collections import defaultdict
from datetime import date
import json

from ..forecast.trading_calendar import consecutive_observed_sessions, previous_session
from . import cross_contributions, cross_rights, performance_ledger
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


def forward(db, versions, capital, *, personal=False):
    rows = []
    for version in sorted(versions, key=lambda v: v["control"]):
        if version["capital"] != capital:
            raise ValueError("模拟账户本金与回测不一致")
        points = [json.loads(raw) for raw, in db.execute(
            "SELECT point FROM paper_point WHERE id=? ORDER BY at LIMIT 2001", (version["id"],))]
        if personal:
            from . import personal_rights
            personal_rights.reconcile(db, version["id"], points)
        else:
            cross_rights.reconcile(db, version["id"], points)
        if len(points) > 2000:
            raise ValueError("超过单账户复盘上限，请按研究期拆分")
        closes = [p for p in points if p["at"][11:16] == "15:00"]
        label = ("对照" if version["control"] else "主账户") + f" #{version['id']}"
        review = cross_contributions.trade_review(points, capital, detail=True)
        if review.get("reason"):
            rows.append(dict(label=label, rule=str(version["id"]), reason=review["reason"]))
            continue
        rows.append(dict(label=label, rule=str(version["id"]), reason=None, review=review,
                         confirmedEmpty={k: t for p in closes for k, t in p.get("confirmedEmpty", {}).items()},
                         start=closes[0]["at"][:10], end=closes[-1]["at"][:10],
                         net=closes[-1]["equity"] / capital - 1,
                         benchmark=closes[-1]["benchmark"] / capital - 1 if closes[-1].get("benchmark") else None))
    return rows


def prospective_validation(db, versions, store):
    """Validate the frozen pair only on new, contiguous, settled closes after enrollment."""
    if len(versions) != 2 or {v["control"] for v in versions} != {False, True}:
        return dict(windows=[], days=0, reason="未开设配对模拟账户")
    legs = []
    for v in sorted(versions, key=lambda item: item["control"]):
        if not v.get("started"):
            return dict(windows=[], days=0, reason="等待配对账户启动")
        closes = db.execute("""SELECT substr(at,1,10), json_extract(point,'$.equity'),
            json_array_length(point,'$.stale'), json_extract(point,'$.unresolvedActions')
            FROM paper_point WHERE id=? AND at>? AND substr(at,12,5)='15:00' ORDER BY at""",
                            (v["id"], v["started"]))
        marks = [{"day": d, "equity": eq, "stale": stale, "unresolvedActions": json.loads(keys or "[]")}
                 for d, eq, stale, keys in closes]
        cross_rights.reconcile(db, v["id"], marks)
        legs.append({p["day"]: p["equity"] / v["capital"] if p["equity"] and p["equity"] > 0
                     and not p["stale"] and not p["unresolvedActions"] else None for p in marks})
    dates = sorted(legs[0].keys() | legs[1].keys())
    if not dates:
        return dict(windows=[], days=0, reason="等待配对账户首次收盘")
    prior = previous_session(date.fromisoformat(dates[0]))
    levels = performance_ledger.benchmark_levels(store, [str(prior), *dates], 100000.) if prior else {}
    points = {d: [leg.get(d) for leg in legs] + [levels.get(d)] for d in dates}
    # Never let an absent first session turn inception P&L into a ten-day return.
    aligned = prior and all(str(prior) <= v["started"][:10] <= dates[0] for v in versions)
    points[str(prior)] = [1., 1., 100000.] if aligned else [None, None, None]
    rows = []
    for end in range(9, len(dates), 5):
        start = end - 9
        base = dates[start - 1] if start else str(prior)
        span = [base, *dates[start:end + 1]]
        if (not prior or any(None in points[d] for d in span)
                or not all(consecutive_observed_sessions(date.fromisoformat(a), date.fromisoformat(b))
                           for a, b in zip(span, span[1:]))):
            continue
        main, control, benchmark = (x / y - 1 for x, y in zip(points[dates[end]], points[base]))
        rows.append(dict(start=dates[start], end=dates[end], days=10, net=main, control=control, benchmark=benchmark))
    expected = max(0, (len(dates) - 5) // 5)
    reason = ("等待满十个收盘日" if not expected else
              "已跳过估值、权益、日期或基准不完整的窗口" if len(rows) < expected else None)
    return dict(windows=rows[-12:], days=len(dates), reason=reason)


def paired_sample(study, phase):
    sample = study["execution"][phase]
    days = [row[0] for row in sample["curve"]]
    revision = study["validation"].get("revision")
    labels = ("新版本", f"原主策略 #{revision['job']}") if revision else ("主策略", "同条件对照")
    opening = study["validation"].get("openingStudy")
    if opening:
        labels = ("保留整手", f"原主策略 #{opening['job']}")
    arms = []
    for i, (name, role, description, review, orders) in enumerate((
            (labels[0], "strategy", study["adaptation"], "tradeReview", "orders"),
            (labels[1], "control", study["controlDescription"], "controlReview", "controlOrders")), 1):
        report = sample[review]
        arms.append(dict(label=name, rule="BASE" if i == 1 else "CONTROL", description=description,
                         reason=report.get("reason"), gaps=[], review=report, orders=sample[orders],
                         series=[row[i] for row in sample["curve"]], metrics=sample[role]))
    return dict(days=days, minute=arms, benchmark=[sample["indexCurve"][d] for d in days], originalUnresolved=0)


def order_differences(sample):
    """Align both books by session, symbol and side. A missing order differs from a rejected order."""
    grouped = defaultdict(lambda: [[], []])
    for side, key in enumerate(("orders", "controlOrders")):
        for event in sample[key]:
            group = event["at"][:10], event["code"], event["side"]
            record = {k: event.get(k) for k in ("action", "quantityRequested", "fillStatus", "reason")}
            if event["action"] == "成交":
                record.update(quantity=event["quantity"], price=event["price"], fee=event["fee"])
            grouped[group][side].append(record)
    return [dict(day=d, code=c, side=s, strategy=main, control=peer)
            for (d, c, s), (main, peer) in sorted(grouped.items()) if main != peer]


def report(lab, job, phase, source):
    if not job:
        raise ValueError("请选择已复盘的研究")
    with ArchivedTape.read(lab.path) as db:
        db.execute("BEGIN")
        record = db.execute("""SELECT j.request,w.result,j.created FROM paper_job j JOIN paper_walk_result w ON w.job=j.id
                             WHERE j.id=? AND j.state='DONE'""", (job,)).fetchone()
        if not record:
            raise ValueError("研究不存在或未完成")
        request, result = map(json.loads, record[:2])
        if not request.get("portfolioAware") or len(request.get("programs", [])) != 1:
            raise ValueError("需要一套已归档的持仓策略")
        program = request["programs"][0]
        study = result["studies"][program["family"]]
        capital = request["capital"]
        created = record[2]
        if not study.get("validation"):
            data = read(lab.path.parent, job, program, capital, request["researchDate"])
            created = data["created"]
        if source == "forward":
            versions = study["versions"]
            if request.get("personalStudy") == "COST":
                from . import personal_cost_forward
                versions = personal_cost_forward.versions(db, job)
            payload = {"rows": forward(db, versions, capital, personal=bool(request.get("personalStudy")))}
        elif study.get("validation"):
            if source != "minute":
                raise ValueError("该策略按开盘五分钟撮合，未运行日线近似")
            payload = historical(paired_sample(study, phase), source)
            if study["validation"].get("openingStudy"):
                sample = study["execution"][phase]
                payload["lotDecisions"] = sample.get("lotDecisions", [[], []])[0]
                payload["stockEffects"] = [{"code": s["code"], "net": s["net"]}
                                           for s in sample["contributions"]["stocks"] if s["net"]]
            if study["validation"].get("revision") or study["validation"].get("openingStudy"):
                from .cross_revision_evidence import partial_sales
                payload["differences"] = order_differences(study["execution"][phase])
                payload["partialSales"] = partial_sales(study["execution"][phase],
                                                        study["selection"]["sessions"], control=True)
        else:
            payload = historical(data["phases"][phase], source)
    codes = {t["code"] for r in payload["rows"] for t in r.get("review", {}).get("trades", [])}
    for field in ("differences", "lotDecisions", "stockEffects"):
        codes.update(row["code"] for row in payload.get(field, []))
    codes.update(s["alternative"] for r in payload["rows"] for s in r.get("review", {}).get("switches", []))
    names = {c: study["selection"]["names"][c] for c in codes if c in study["selection"]["names"]}
    return dict(job=job, capital=capital, created=created, names=names, **payload)
