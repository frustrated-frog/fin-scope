"""Persistent daily research campaigns extending the existing paper research queue."""
from contextlib import closing
import hashlib
import json
import sqlite3
from datetime import date
from statistics import median
from types import SimpleNamespace

from ..research_archive import DB_NAME
from . import cross_alpha_evidence, cross_execution, cross_live, cross_screen, daily_python
from .cross_panel import CrossPanel
from .cross_protocol import BRIEFS, CrossBatch, CrossProgram, author_batch, author_discovery, choose_funding, review_batch
from .cross_signals import ResearchPanel
from .python_runtime import PythonStrategy, image_id
from .research_capital import DEFAULT_CAPITAL, capital_title


def enqueue(jobs, day, programs=None, *, fill=False):
    request = dict(crossSection=True, researchDate=str(day), origin="Astra · 沪深日频策略",
                   strategyCapital=True, fillRaw=fill)
    if programs is not None:
        request["programs"] = [p.model_dump(mode="json") for p in programs]
    return jobs.submit(request, "cross-section:full:" + str(day))


def enqueue_discovery(jobs, day, split, *, fill=False, fill_closes=False):
    if split >= day:
        raise ValueError("留出起点必须早于研究截止日")
    request = dict(crossSection=True, alphaDiscovery=True, researchDate=str(day), holdoutStart=str(split),
                   origin="Astra · 横截面收益机制", strategyCapital=True, fillRaw=fill, fillCloses=fill_closes)
    return jobs.submit(request, f"cross-section:alpha-v1:{day}:{split}")


def enqueue_revision(jobs, source, *, fill=False):
    with jobs.lab.db() as db:
        record = db.execute("""SELECT request FROM paper_job
            WHERE id=? AND state='DONE' AND json_extract(request,'$.crossSection')=1""", (source,)).fetchone()
    if not record:
        raise ValueError("找不到已完成的原日频策略研究")
    old = json.loads(record["request"])
    families = {"QUALITY", "LOW_RISK", "DISCLOSURE"}
    programs = [p for p in old["programs"] if p["family"] in families]
    if {p["family"] for p in programs} != families:
        raise ValueError("原研究未包含质量、低波动和财报披露代码")
    request = dict(crossSection=True, researchDate=old["researchDate"], origin="Astra · 本金扩展及财报修正",
                   strategyCapital=True, sourceJob=source, programs=programs, fillRaw=fill)
    return jobs.submit(request, f"cross-section:capital:{source}")


def observed_window(root, cutoff):
    path = root / DB_NAME
    if path.is_file():
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            first, end = db.execute("SELECT min(day),max(day) FROM valuation WHERE day<=?", (cutoff,)).fetchone()
        if first:
            return first, end
    raise ValueError("等待有日期的全市场估值档案")


def run(jobs, job, request, invoke, program_type):
    day = request["researchDate"]
    discovery = request.get("alphaDiscovery")
    with jobs.lab.db() as db:
        saved = db.execute("SELECT result FROM paper_walk_result WHERE job=?", (job,)).fetchone()
    result = json.loads(saved[0]) if saved else dict(asOf=day, studies={})
    panel = None
    if discovery:
        jobs.update(job, "DATA", "读取用于收益机制研究的有日期行情和财报")
        first, _ = observed_window(jobs.lab.path.parent, day)
        panel = ResearchPanel(jobs.lab.path.parent, jobs.lab.index_store, first, day)
        dev = [d for d in panel.days if d < request["holdoutStart"]]
        hold = [d for d in panel.days if d >= request["holdoutStart"]]
        if len(dev) < 20 or not 10 <= len(hold) <= 80:
            raise ValueError("需要至少 20 个开发交易日和 10 至 80 个留出交易日")
        evidence = result.setdefault("discovery", {})
        if "development" not in evidence:
            jobs.update(job, "DATA", "计算开发段 5／20／60 日因子预测力与市场状态")
            evidence["development"] = cross_alpha_evidence.investigate(panel, dev)
            with jobs.lab.db() as db:
                save(db, job, result)
        if not request.get("programs"):
            jobs.update(job, "CODING", "Astra 正在用开发段证据提出一个可证伪的完整策略")
            with jobs.lab.db() as db:
                earlier = lessons(db, hold[0], before_job=job)
            candidate = author_discovery(invoke, dev[0], len(hold), evidence["development"], earlier)
            persist_programs(jobs, job, request, [candidate])
        programs = [CrossProgram.model_validate(request["programs"][0])]
        if "holdout" not in evidence:
            jobs.update(job, "VALIDATING", "策略源码已冻结，计算留出段预测力")
            evidence["holdout"] = cross_alpha_evidence.investigate(panel, hold)
            a06 = cross_alpha_evidence.a06_review(jobs.lab.path.parent)
            if a06 and a06["end"] <= day:
                evidence["a06"] = a06
            with jobs.lab.db() as db:
                save(db, job, result)
    else:
        if not request.get("programs"):
            jobs.update(job, "CODING", "Astra 正在按原创文献设计五套沪深日频策略")
            first, end = observed_window(jobs.lab.path.parent, day)
            persist_programs(jobs, job, request, author_batch(invoke, first, end))
        programs = [CrossProgram.model_validate(p) for p in request["programs"]] if request.get("sourceJob") else (
            CrossBatch.model_validate(dict(programs=request["programs"])).programs
        )
        if len(result["studies"]) < len(programs):
            jobs.update(job, "DATA", "读取当时可见的每日成员、财报版本及日线")
            panel = CrossPanel(jobs.lab.path.parent, jobs.lab.index_store, min(str(p.start) for p in programs), day)
    pinned_image = result.get("image") or image_id()
    result["image"] = pinned_image
    funding = result.get("funding", {})
    tape = None
    if request.get("strategyCapital") and panel:
        if not panel.days:
            raise ValueError("缺少研究区间的指数收盘和交易日")
        tape = cross_execution.ArchivedTape(jobs.lab.path.parent, panel.days[0], panel.days[-1])
        if not funding:
            jobs.update(job, "DATA", "根据目标权重与整手预算确定虚拟研究本金")
            funding = choose_funding(invoke, funding_inputs(panel, programs, tape, pinned_image))
            result["funding"] = funding
            with jobs.lab.db() as db:
                save(db, job, result)
    for candidate in programs:
        if candidate.family in result["studies"]:
            continue
        jobs.update(job, "DEVELOPMENT", "运行日频开发段与时间留出检验 · " + candidate.name)
        row = {k: v for k, v in candidate.model_dump(mode="json").items() if k != "code"}
        if not discovery:
            row["source"] = BRIEFS[candidate.family][0]
        terms = funding.get(candidate.family)
        if terms:
            row["funding"] = terms
        try:
            with PythonStrategy(candidate.code, pinned_image) as runtime:
                development, holdout = cross_screen.evaluate(panel, candidate, runtime, terms["amount"]) if terms else (
                    cross_screen.evaluate(panel, candidate, runtime)
                )
            row.update(development=development, holdout=holdout)
            if terms:
                jobs.update(job, "VALIDATING", "按已选本金回放次日真实开盘撮合 · " + candidate.name)
                required = cross_execution.needs(development)
                for code, days in cross_execution.needs(holdout).items():
                    required[code] = sorted(set(required.get(code, [])) | set(days))
                tape.warm(required, request.get("fillRaw", False))
                signals = set(development["decisions"]) | set(holdout["decisions"])
                completed_closes = (tape.warm_closes(required, signals)
                                    if request.get("fillRaw") or request.get("fillCloses") else 0)
                row["execution"] = {
                    phase: cross_execution.replay(panel, row[phase], tape, terms["amount"])
                    for phase in ("development", "holdout")
                }
                missing = cross_execution.missing_openings(row["execution"].values())
                if request.get("fillRaw") and missing:
                    tape.warm(missing, fill=True)
                    row["execution"] = {
                        phase: cross_execution.replay(panel, row[phase], tape, terms["amount"])
                        for phase in ("development", "holdout")
                    }
                row["execution"]["officialClosesAdded"] = completed_closes
                row["execution"]["dataErrors"] = {c: tape.errors[c] for c in required.keys() & tape.errors.keys()}
        except (ValueError, OSError, BrokenPipeError) as exc:
            jobs.update(job, "DEBUG", f"{candidate.name} · {str(exc)[:300]}")
            row["error"] = str(exc)[:400]
        with jobs.lab.db() as db:
            row["versions"] = []
            result["studies"][candidate.family] = row
            save(db, job, result)
    jobs.update(job, "ASSESS", "Astra 正在评议冻结策略的留出证据")
    choices = review_batch(invoke, result["studies"], evidence=result.get("discovery"))
    with jobs.lab.db() as db:
        db.execute("BEGIN IMMEDIATE")
        for candidate in programs:
            row = result["studies"][candidate.family]
            review = choices.get(candidate.family)
            if not review:
                continue
            row["review"] = review.reason
            requested = request.get("sourceJob") and candidate.family in ("QUALITY", "LOW_RISK")
            executable = row.get("execution", {}).get("holdout", {}).get("strategy", {}).get("fills")
            valid_observation = (review.observe and row["holdout"]["distinctDecisions"]
                                 and row["holdout"]["sessionsWithTargets"] and (not row.get("funding") or executable))
            if not discovery and (requested or valid_observation):
                row["versions"] = publish(jobs, db, job, candidate, pinned_image, row, program_type)
        save(db, job, result)
        count = sum(bool(row["versions"]) for row in result["studies"].values())
        db.execute("""UPDATE paper_job SET state='DONE',log=json_insert(log,'$[#]',?) WHERE id=?""",
                   (f"{len(programs)} 套策略完成研究，{count} 套进入独立前向观察", job))


def persist_programs(jobs, job, request, programs):
    request["programs"] = [p.model_dump(mode="json") for p in programs]
    with jobs.lab.db() as db:
        db.execute("UPDATE paper_job SET request=? WHERE id=?", (encoded(request), job))


def funding_inputs(panel, programs, tape, image):
    evidence = {}
    for program in programs:
        available = [d for d in panel.days if d >= str(program.start)]
        dev = available[:-program.holdoutDays]
        day = next((d for d in reversed(dev) if panel.members.get(d)), None)
        weights = {}
        rows = panel.rows(day) if day else {}
        if rows:
            with PythonStrategy(program.code, image) as runtime:
                weights = runtime.decide_cross_section(rows, day, capital=DEFAULT_CAPITAL) or {}
        tape.warm({code: [day] for code in weights})
        raw = tape.closes(day, weights)
        minimums = sorted(cross_live.one_lot_cost(c, raw[c].close) / w for c, w in weights.items() if c in raw)
        evidence[program.family] = dict(
            name=program.name, cadence=program.cadence, signalDay=day, defaultCapital=DEFAULT_CAPITAL,
            targets=len(weights), priced=len(minimums), defaultAffordable=sum(x <= DEFAULT_CAPITAL for x in minimums),
            minimumCapitalForAllObserved=round(max(minimums)) if minimums else None,
            medianOneLotCapital=round(median(minimums)) if minimums else None,
            minimumCapitalFor90Percent=round(minimums[(len(minimums)*9-1)//10]) if minimums else None,
        )
    return evidence


def save(db, job, result):
    db.execute("""INSERT INTO paper_walk_result(job,result) VALUES(?,?)
                  ON CONFLICT(job) DO UPDATE SET result=excluded.result""", (job, encoded(result)))


def lessons(db, before_day, *, before_job=None):
    rows = db.execute("""SELECT j.id,w.result FROM paper_job j JOIN paper_walk_result w ON j.id=w.job
        WHERE json_extract(j.request,'$.crossSection')=1 AND j.state='DONE'
          AND json_extract(j.request,'$.researchDate')<?
          AND (? IS NULL OR j.id<?) ORDER BY j.id DESC LIMIT 3""", (before_day, before_job, before_job))
    return [
        dict(job=job, name=row["name"], hypothesis=row["hypothesis"], review=row.get("review"),
             holdout={k: row["holdout"].get(k) for k in ("start", "end", "net", "baseline", "benchmark")},
             executable={leg: {k: row.get("quoteAudit", row.get("execution", {}).get("holdout", {}))
                                       .get(leg, {}).get(k)
                               for k in ("net", "fees", "fills", "observedOpening", "requested")}
                         for leg in ("strategy", "control")})
        for job, archived in rows for row in json.loads(archived).get("studies", {}).values() if "holdout" in row
    ]


def attribute_october(jobs, job):
    from .cross_attribution import october

    with jobs.lab.db() as db:
        saved = db.execute("SELECT result FROM paper_walk_result WHERE job=?", (job,)).fetchone()
    if not saved:
        raise ValueError("缺少归档的低波动组合")
    row = json.loads(saved[0]).get("studies", {}).get("LOW_RISK", {})
    if row.get("octoberAttribution"):
        return row["octoberAttribution"]
    result = october(jobs.lab.path.parent, row)
    if result is None:
        raise ValueError("缺少 2026 年 10 月的低波动整手补核及冻结权重")
    with jobs.lab.db() as db:
        db.execute("BEGIN IMMEDIATE")
        latest = json.loads(db.execute("SELECT result FROM paper_walk_result WHERE job=?", (job,)).fetchone()[0])
        study = latest["studies"]["LOW_RISK"]
        if study.get("octoberAttribution"):
            return study["octoberAttribution"]
        if study.get("quoteAudit") != row["quoteAudit"] or study["holdout"] != row["holdout"]:
            raise ValueError("原研究在归因期间更新，请重试")
        study["octoberAttribution"] = result
        save(db, job, latest)
    return result


def audit_quotes(jobs, job, family):
    with jobs.lab.db() as db:
        saved = db.execute("""SELECT w.result FROM paper_job j JOIN paper_walk_result w ON j.id=w.job
            WHERE j.id=? AND j.state='DONE' AND json_extract(j.request,'$.crossSection')=1""", (job,)).fetchone()
    if not saved:
        raise ValueError("等待独立研究完成再补核行情")
    result = json.loads(saved[0])
    row = result["studies"].get(family)
    if not row or "holdout" not in row.get("execution", {}):
        raise ValueError("缺少对应策略的留出段可执行回放")
    if row.get("quoteAudit"):
        return row["quoteAudit"]
    prior = row["execution"]["holdout"]
    sample = row["holdout"]
    index = SimpleNamespace(index=prior["indexCurve"])
    tape = cross_execution.ArchivedTape(jobs.lab.path.parent, prior["start"], prior["end"])
    needed = cross_execution.needs(sample)
    tape.warm(needed)
    completed = tape.warm_closes(needed, sample["decisions"])
    replay = cross_execution.replay(index, sample, tape, prior["capital"])
    missing = cross_execution.missing_openings([replay])
    if missing:
        tape.warm(missing, fill=True)
        replay = cross_execution.replay(index, sample, tape, prior["capital"])
    audit = dict(replay, officialClosesAdded=completed)
    with jobs.lab.db() as db:
        db.execute("BEGIN IMMEDIATE")
        current = db.execute("SELECT result FROM paper_walk_result WHERE job=?", (job,)).fetchone()
        latest = json.loads(current[0])
        study = latest["studies"][family]
        if not study.get("quoteAudit"):
            study["quoteAudit"] = audit
            save(db, job, latest)
        return study["quoteAudit"]


def recheck_volatility(jobs, job, invoke, program_type):
    with jobs.lab.db() as db:
        record = db.execute("""SELECT j.request,w.result FROM paper_job j JOIN paper_walk_result w ON j.id=w.job
            WHERE j.id=? AND j.state='DONE' AND json_extract(j.request,'$.crossSection')=1""", (job,)).fetchone()
    if not record:
        raise ValueError("找不到已完成的日频研究")
    result = json.loads(record["result"])
    study = result["studies"].get("LOW_RISK", {})
    if study.get("supplementalReview"):
        return study["supplementalReview"]
    if study.get("versions") or not study.get("holdout", {}).get("curve"):
        raise ValueError("仅对缺少波动率证据、尚未开户的原研究补充评议")
    for phase in ("development", "holdout"):
        study[phase].update(cross_screen.volatility(study[phase]["curve"]))
    review = review_batch(invoke, {"LOW_RISK": study})["LOW_RISK"]
    with jobs.lab.db() as db:
        db.execute("BEGIN IMMEDIATE")
        current = db.execute("SELECT result FROM paper_walk_result WHERE job=?", (job,)).fetchone()[0]
        if json.loads(current)["studies"]["LOW_RISK"].get("supplementalReview"):
            return json.loads(current)["studies"]["LOW_RISK"]["supplementalReview"]
        if current != record["result"]:
            raise ValueError("研究结果在补充评议期间有更新，请重新加载")
        study["supplementalReview"] = review.reason
        if review.observe and study["holdout"]["distinctDecisions"] and study["holdout"]["sessionsWithTargets"]:
            batch = CrossBatch.model_validate(dict(programs=json.loads(record["request"])["programs"]))
            original = next(p for p in batch.programs if p.family == "LOW_RISK")
            study["versions"] = publish(jobs, db, job, original, result["image"], study, program_type)
        save(db, job, result)
        status = "低波动补充评议完成，已开户" if study["versions"] else "低波动补充评议完成，保留研究证据"
        db.execute("UPDATE paper_job SET log=json_insert(log,'$[#]',?) WHERE id=?", (status, job))
    return review.reason


def observe_discovery(jobs, job, program_type):
    with jobs.lab.db() as db:
        db.execute("BEGIN IMMEDIATE")
        record = db.execute("""SELECT j.request,w.result FROM paper_job j JOIN paper_walk_result w ON j.id=w.job
            WHERE j.id=? AND j.state='DONE' AND json_extract(j.request,'$.alphaDiscovery')=1""", (job,)).fetchone()
        if not record:
            raise ValueError("等待收益机制研究完成")
        request, result = map(json.loads, record)
        candidate = CrossProgram.model_validate(request["programs"][0])
        row = result["studies"][candidate.family]
        if row["versions"]:
            return row["versions"]
        if not row.get("execution", {}).get("holdout"):
            raise ValueError("新研究缺少冻结权重的整手回放")
        row["versions"] = publish(jobs, db, job, candidate, result["image"], row, program_type, paired=True)
        save(db, job, result)
        db.execute("UPDATE paper_job SET log=json_insert(log,'$[#]',?) WHERE id=?",
                   ("已独立开启同本金策略和对照两组前向观察", job))
        return row["versions"]


def publish(jobs, db, job, candidate, image, evidence, program_type, *, paired=False):
    # The hash identifies the pinned programme and research result. Prospective inputs are dated separately.
    digest = hashlib.sha256(encoded([candidate.model_dump(mode="json"), evidence]).encode()).hexdigest()
    ids = []
    terms = evidence.get("funding")
    capitals = (terms["amount"],) if terms else daily_python.LEGACY_CAPITALS
    variants = ((capitals[0], False), (capitals[0], True)) if paired else ((capital, False) for capital in capitals)
    for capital, control in variants:
        suffix = " · 对照" if control else ""
        rule = program_type(name=(candidate.name + suffix + " · " + capital_title(capital))[:100], code=candidate.code,
                            hypothesis=candidate.hypothesis, factor=candidate.adaptation)
        request = dict(pool="COHORT", source="沪深每日估值证券名单", codes=[], capital=capital,
                       origin="Astra · 日频策略研究", autoStart=False, crossCadence=candidate.cadence,
                       strategyCapital=bool(terms))
        if paired:
            request.update(crossSignalSet="ALPHA_V1", crossControl=control)
        metadata = {k: v for k, v in evidence.items() if k != "versions"}
        summary = dict(engine="DAILY_CROSS_SECTION_SCREEN_V1", crossResearch=metadata, curve=[])
        executable = evidence.get("execution", {}).get("holdout")
        if executable:
            leg = executable["control" if control else "strategy"]
            summary.update(engine="DAILY_CROSS_SECTION_EXECUTION_V2", fills=leg["fills"],
                           fees=leg["fees"], trades=executable["controlOrders" if control else "orders"],
                           curve=[dict(at=day + "T15:00:00+08:00", equity=(base if control else main) * capital,
                                       control=(main if control else base) * capital,
                                       benchmark=executable["indexCurve"][day] * capital)
                                  for day, main, base in executable["curve"]])
        key = f"cross-section:{job}:{candidate.family}:{capital}" + (":control" if control else "")
        version = jobs.insert_version(db, key, request, rule, image, digest, summary)
        jobs.lab.open_account(db, version, jobs.lab.spec(db, version))
        ids.append(dict(id=version, capital=capital, **({"control": control} if paired else {})))
    return ids


def reports(jobs):
    with jobs.lab.db() as db:
        jobs.schema(db)
        campaigns = db.execute("""SELECT j.id,j.state,j.request,j.log,w.result FROM paper_job j
            LEFT JOIN paper_walk_result w ON j.id=w.job
            WHERE json_extract(j.request,'$.crossSection')=1 ORDER BY j.id DESC LIMIT 5""").fetchall()
        rows = []
        for campaign in campaigns:
            data = json.loads(campaign["result"] or "{}")
            request = json.loads(campaign["request"])
            studies = list(data.get("studies", {}).values())
            for study in studies:
                if study["family"] == "DISCLOSURE" and not request.get("strategyCapital"):
                    study["notice"] = "已归档的旧利润增速口径。修正结果见独立复核任务。"
                if study.get("quoteAudit"):
                    trim_execution(study["quoteAudit"])
                for phase in ("development", "holdout"):
                    if phase in study:
                        if "curve" in study[phase] and "dailyVolatility" not in study[phase]:
                            study[phase].update(cross_screen.volatility(study[phase]["curve"]))
                        study[phase].pop("curve", None)
                        study[phase].pop("decisions", None)
                        executable = study.get("execution", {}).get(phase)
                        if executable:
                            trim_execution(executable)
                versions = []
                for version in study["versions"]:
                    account = db.execute("SELECT started,lifecycle,status,book FROM paper_account WHERE id=?",
                                         (version["id"],)).fetchone()
                    if account:
                        versions.append(dict(version, started=account["started"], lifecycle=account["lifecycle"],
                                             status=account["status"], plan=json.loads(account["book"]).get("crossPlan"),
                                             exposure=json.loads(account["book"]).get("crossRealized")))
                study["forward"] = daily_python.forward_pair(db, versions, jobs.lab.index_store)
                study["versions"] = versions
            rows.append(dict(id=campaign["id"], state=campaign["state"],
                             day=request["researchDate"], sourceJob=request.get("sourceJob"), studies=studies,
                             discovery=data.get("discovery"),
                             message=(json.loads(campaign["log"]) or ["等待日频研究"])[-1]))
    return rows


def trim_execution(sample):
    for key in ("curve", "orders", "controlOrders", "indexCurve"):
        sample.pop(key, None)


def encoded(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


if __name__ == "__main__":
    from argparse import ArgumentParser
    from datetime import date, datetime, timedelta
    from pathlib import Path

    from ..forecast.trading_calendar import previous_session
    from .engine import SHANGHAI
    from .lab import PaperLab

    parser = ArgumentParser(description="登记幂等的首批 Astra 沪深日频策略研究")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--date", type=date.fromisoformat)
    parser.add_argument("--programs", type=Path, help="沿用已经生成并保存的五套 Astra 策略原稿")
    parser.add_argument("--from-campaign", type=int, help="沿用已有策略代码开展独立本金研究及财报修正")
    parser.add_argument("--discover", type=date.fromisoformat, metavar="HOLDOUT_START", help="独立 Alpha 研究及留出起点")
    parser.add_argument("--fill-closes", action="store_true", help="补取日频方案制定所需的官方未复权收盘")
    parser.add_argument("--fill-raw", action="store_true", help="为冻结决策补取缺失历史原始行情")
    parser.add_argument("--observe-discovery", type=int, metavar="JOB", help="用独立前向账户观测冻结策略及同条件对照")
    parser.add_argument("--attribute-october", type=int, metavar="JOB", help="归因已冻结低波动策略和对照的十月亏损")
    parser.add_argument("--audit-quotes", type=int, metavar="JOB", help="补核已完成研究的留出历史行情")
    parser.add_argument("--family", choices=tuple(BRIEFS), default="QUALITY")
    parser.add_argument("--review-volatility", type=int, metavar="JOB", help="只补评已冻结低波动策略的原定指标")
    args = parser.parse_args()
    now = datetime.now(SHANGHAI)
    day = previous_session(now.date() + timedelta(days=int(now.hour >= 15)))
    if not day or (args.date and (args.date > day or previous_session(args.date + timedelta(days=1)) != args.date)):
        parser.error("研究日期必须对应已完成的交易日")
    programs = CrossBatch.model_validate(dict(programs=json.loads(args.programs.read_bytes()))).programs if args.programs else None
    lab = PaperLab(args.data_dir / "paper-trading.db", lambda: None)
    if args.observe_discovery:
        from .research import Program
        print(encoded(observe_discovery(lab.jobs, args.observe_discovery, Program)))
    elif args.attribute_october:
        print(encoded(attribute_october(lab.jobs, args.attribute_october)))
    elif args.review_volatility:
        from .research import invoke, Program
        print(encoded({"review": recheck_volatility(lab.jobs, args.review_volatility, invoke, Program)}))
    elif args.audit_quotes:
        audit = audit_quotes(lab.jobs, args.audit_quotes, args.family)
        trim_execution(audit)
        print(encoded(audit))
    elif args.discover:
        print(encoded(enqueue_discovery(lab.jobs, args.date or day, args.discover, fill=args.fill_raw, fill_closes=args.fill_closes)))
    elif args.from_campaign:
        print(encoded(enqueue_revision(lab.jobs, args.from_campaign, fill=args.fill_raw)))
    else:
        print(encoded(enqueue(lab.jobs, args.date or day, programs, fill=args.fill_raw)))
