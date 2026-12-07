"""Register independently funded forward comparisons from frozen research."""
from argparse import ArgumentParser
from datetime import datetime
import json
from pathlib import Path
from statistics import fmean

from . import cross_job, decision_inputs
from .alpha_daily import get
from .cross_protocol import ClockedProgram
from .engine import ENGINE, INTERVAL, SHANGHAI, Rule, money
from .existing_strategy_study import quality_source, version
from .lab import PaperLab
from .minute_review import order_counts
from .research import Program

MOMENTUM_KEY = "existing-forward:momentum-hold-two:1"
QUALITY_KEY = "existing-forward:quality-roe:25"
CAPITAL_KEYS = {10000: "existing-forward:momentum-capital:1:10000", 100000: "existing-forward:momentum-capital:1:100000"}


def register_capital(lab, opened_at):
    """Synchronized accounts with the frozen #1 strategy and different cash balances."""
    stamp = opened_at.astimezone(SHANGHAI).isoformat()
    with lab.db() as db:
        db.execute("BEGIN IMMEDIATE")
        original, _ = version(db, 1)
        versions = []
        for capital, key in CAPITAL_KEYS.items():
            existing = db.execute("SELECT id FROM paper_version WHERE fingerprint=?", (key,)).fetchone()
            if existing:
                versions.append(dict(id=existing["id"], capital=capital))
                continue
            spec = {**original, "capital": capital, "parent": None,
                    "origin": f"#1 本金同日起步对照 · {capital:,} 元 · 原评分、入场及退出"}
            history = dict(engine=ENGINE, curve=[], reference=1, forwardStudy="MOMENTUM_CAPITAL")
            identifier = db.execute("INSERT INTO paper_version(fingerprint,spec,history,created) VALUES(?,?,?,?)",
                                    (key, cross_job.encoded(spec), cross_job.encoded(history), stamp)).lastrowid
            lab.open_account(db, identifier, lab.spec(db, identifier), started=stamp)
            versions.append(dict(id=identifier, capital=capital))
        return versions


def capital_status(db):
    versions = db.execute("""SELECT v.id,v.spec,a.started,a.status,a.lifecycle FROM paper_version v
        JOIN paper_account a ON a.id=v.id WHERE v.fingerprint IN (?,?) ORDER BY v.id""", tuple(CAPITAL_KEYS.values())).fetchall()
    if len(versions) != len(CAPITAL_KEYS):
        return None
    ids = [r["id"] for r in versions]
    closes = db.execute("""SELECT at FROM paper_point WHERE id IN (?,?) AND substr(at,12,5)='15:00'
        AND json_array_length(point,'$.stale')=0 GROUP BY at HAVING count(*)=2 ORDER BY at""", ids).fetchall()
    latest = closes[-1][0] if closes else None
    arms = []
    for item in versions:
        capital = json.loads(item["spec"])["capital"]
        arm = dict(id=item["id"], capital=capital, started=item["started"], status=item["status"], lifecycle=item["lifecycle"])
        if latest:
            point = json.loads(db.execute("SELECT point FROM paper_point WHERE id=? AND at=?", (item["id"], latest)).fetchone()[0])
            totals = db.execute("""SELECT sum(json_extract(e.value,'$.action')='成交'),
                sum(json_extract(e.value,'$.reason')='可用资金不足一个交易单位') FROM paper_point p,
                json_each(p.point,'$.events') e WHERE p.id=? AND p.at<=?""", (item["id"], latest)).fetchone()
            arm.update(net=point["equity"]/capital-1, benchmark=point["benchmark"]/capital-1,
                       exposure=1-point["cash"]/point["equity"], fills=totals[0] or 0, belowLot=totals[1] or 0)
        arms.append(arm)
    session = capital_session(db, ids, json.loads(versions[0]["spec"])["codes"])
    return dict(day=latest[:10] if latest else None, closes=len(closes), arms=arms, session=session)


def capital_session(db, ids, pool):
    day = db.execute("""SELECT substr(max(a.at),1,10) FROM paper_point a
        JOIN paper_point b ON b.id=? AND b.at=a.at WHERE a.id=?""", (ids[1], ids[0])).fetchone()[0]
    if day is None:
        return None
    paired = db.execute("""SELECT a.at,a.point,b.point,x.payload,y.payload FROM paper_point a
        JOIN paper_point b ON b.id=? AND b.at=a.at
        LEFT JOIN paper_decision_input x ON x.id=a.id AND x.at=a.at
        LEFT JOIN paper_decision_input y ON y.id=b.id AND y.at=b.at
        WHERE a.id=? AND a.at>=? AND a.at<? ORDER BY a.at""", (ids[1], ids[0], day, day+"Z")).fetchall()
    points = [[], []]
    selection = [0., 0.]
    same_input = priced_intervals = 0
    previous = None
    for at, first, second, payload_a, payload_b in paired:
        current = [json.loads(first), json.loads(second)]
        for series, point in zip(points, current):
            series.append(point)
        marks = None
        if payload_a and payload_b:
            windows, _, universe = decision_inputs.decode(payload_a)
            other, _, other_universe = decision_inputs.decode(payload_b)
            if windows == other and universe == other_universe:
                same_input += 1
                if set(windows) == set(pool):
                    marks = {code: rows[-1].close for code, rows in windows.items()}
        end = datetime.fromisoformat(at)
        if marks and previous and end-previous[0] == INTERVAL:
            _, previous_marks, previous_points = previous
            returns = {code: price / previous_marks[code] - 1 for code, price in marks.items()}
            pool_return = fmean(returns.values())
            positions = [point.get("positionValues") for point in previous_points]
            if all(values is not None and values.keys() <= returns.keys() for values in positions):
                for i, values in enumerate(positions):
                    selection[i] += sum(value * (returns[code]-pool_return) for code, value in values.items())
                priced_intervals += 1
        previous = (end, marks, current) if marks else None
    arms = []
    for i, series in enumerate(points):
        events = [event for point in series for event in point["events"]]
        counts = order_counts(events)
        attempts = counts["fills"] + sum(counts["rejected"].values())
        exposure = fmean((point["equity"]-point["cash"]-point.get("receivable", 0.)) / point["equity"] for point in series)
        arms.append(dict(id=ids[i], **counts, attempts=attempts, fillRate=counts["fills"]/attempts if attempts else None,
                         averageExposure=exposure, selectionPnl=money(selection[i]) if priced_intervals else None))
    return dict(day=day, at=paired[-1][0], common=len(paired), sameInput=same_input, pricedIntervals=priced_intervals, arms=arms)


def register(lab, opened_at):
    stamp = opened_at.astimezone(SHANGHAI).isoformat()
    root = lab.path.parent
    momentum = get(root / "existing-strategy-1-study.json")
    quality = get(root / "existing-strategy-QUALITY-study.json")
    if not momentum or not quality:
        raise ValueError("需要已归档的 #1 最短持有及 #25 ROE 独立复验证据")
    with lab.db() as db:
        lab.jobs.schema(db)
        db.execute("BEGIN IMMEDIATE")
        return dict(momentum=enroll_momentum(lab, db, momentum, stamp),
                    quality=enroll_quality(lab, db, quality, stamp))


def enroll_momentum(lab, db, study, stamp):
    row = db.execute("SELECT id FROM paper_version WHERE fingerprint=?", (MOMENTUM_KEY,)).fetchone()
    if row:
        return row["id"]
    original, _ = version(db, 1)
    rule = Rule.model_validate(original["rule"]).model_copy(
        update=dict(name="五分钟量价动量 · 至少持有两个交易日", minimumHoldSessions=2)
    )
    spec = {**original, "rule": rule.model_dump(mode="json"), "parent": 1,
            "origin": "#1 同步前向对照 · 只改变最短持有"}
    metadata = dict(engine=ENGINE, curve=[], reference=1, forwardStudy="MOMENTUM_HOLD_TWO",
                    historicalEvidence=dict(start=study["start"], end=study["end"],
                                            strategy=study["arms"]["最短持有"], control=study["arms"]["原规则"]))
    identifier = db.execute("INSERT INTO paper_version(fingerprint,spec,history,created) VALUES(?,?,?,?)",
                            (MOMENTUM_KEY, cross_job.encoded(spec), cross_job.encoded(metadata), stamp)).lastrowid
    # The parent initializes a separate cash-funded control inside the same quote/timestamp stream.
    lab.open_account(db, identifier, lab.spec(db, identifier), started=stamp)
    return identifier


def enroll_quality(lab, db, study, stamp):
    registered = db.execute("""SELECT w.result FROM paper_job j JOIN paper_walk_result w ON w.job=j.id
        WHERE j.auto_key=?""", (QUALITY_KEY,)).fetchone()
    if registered:
        return json.loads(registered[0])["studies"]["QUALITY"]["versions"]
    source = db.execute("""SELECT j.request,w.result FROM paper_job j JOIN paper_walk_result w ON w.job=j.id
        WHERE j.id=25 AND j.state='DONE'""").fetchone()
    if not source:
        raise ValueError("找不到已完成的 #25 冻结策略")
    parent, archive = map(json.loads, source)
    previous = next(row for row in parent["programs"] if row["family"] == "QUALITY")
    candidate = ClockedProgram.model_validate({
        **previous, "labelClock": "MONTHLY", "name": "低市净率股票池 · ROE 单因子",
        "hypothesis": "在原低市净率候选池中，仅叠加已披露 ROE 排名能否改善独立前向扣费收益？",
        "falsifier": "新共同收盘样本中扣费结果与风险未体现相对纯价值对照的改善。",
        "originalMethod": "沿用 #25 价值排序、同一候选半池、20 只和原线性配重。",
        "adaptation": "仅把质量加分替换为 ROE 百分位，使用整手、前向开盘撮合和剩余目标规则。",
        "controlDescription": "同日报价、名单、本金和调仓规则，去掉 ROE 加分，只保留原价值分。",
        "code": quality_source(previous["code"], "roe[c]"),
    })
    request = dict(crossSection=True, researchDate=stamp[:10], referenceJob=25,
                   origin="价值＋质量独立前向复验", programs=[candidate.model_dump(mode="json")])
    identifier = db.execute("""INSERT INTO paper_job(state,request,created,auto_key,log)
        VALUES('DONE',?,?,?,?)""", (cross_job.encoded(request), stamp, QUALITY_KEY,
                                    cross_job.encoded(["原 ROE 研究规则已冻结，两组各自现金起步"]))).lastrowid
    evidence = {k: v for k, v in candidate.model_dump(mode="json").items() if k != "code"}
    evidence["funding"] = archive["studies"]["QUALITY"]["funding"]
    evidence["historicalEvidence"] = dict(start=study["start"], end=study["end"], **study["arms"]["仅 ROE"])
    evidence["versions"] = cross_job.publish(lab.jobs, db, identifier, candidate, archive["image"], evidence,
                                             Program, paired=True, opened_at=stamp)
    evidence["dailyExecution"] = dict(method="TDX_DAILY_OPEN_TARGET_V2", unavailableDates=study["unavailableDates"],
                                      holdout=study["arms"]["仅 ROE"])
    cross_job.save(db, identifier, dict(asOf=stamp[:10], studies={"QUALITY": evidence}))
    return evidence["versions"]


def momentum_status(db):
    account = db.execute("""SELECT a.id,a.started,a.book FROM paper_account a JOIN paper_version v ON a.id=v.id
        WHERE v.fingerprint=?""", (MOMENTUM_KEY,)).fetchone()
    if not account:
        return None
    values = db.execute("""SELECT at,point FROM paper_point
        WHERE id=? AND substr(at,12,5)='15:00' AND json_type(point,'$.control') IS NOT NULL ORDER BY at""",
                        (account["id"],)).fetchall()
    result = dict(id=account["id"], started=account["started"], commonCloses=len(values))
    if values:
        book = json.loads(account["book"])
        point = json.loads(values[-1]["point"])
        capital = db.execute("SELECT json_extract(spec,'$.capital') FROM paper_version WHERE id=?",
                             (account["id"],)).fetchone()[0]
        result.update(day=values[-1]["at"][:10], net=point["equity"]/capital-1, control=point["control"]/capital-1,
                      benchmark=point["benchmark"]/capital-1, fills=book["fills"], controlFills=book["control"]["fills"])
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--capital-only", action="store_true")
    args = parser.parse_args()
    lab = PaperLab(args.data_dir / "paper-trading.db", lambda: None)
    run = register_capital if args.capital_only else register
    print(cross_job.encoded(run(lab, datetime.now(SHANGHAI))))
