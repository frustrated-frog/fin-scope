"""Persistent daily research campaigns extending the existing paper research queue."""
from contextlib import closing, nullcontext
import hashlib
import json
import sqlite3
from datetime import date, datetime
from statistics import median
from types import SimpleNamespace

from ..providers.base import ProviderError
from ..research_archive import DB_NAME
from ..research_panel import stock_key, valid_bar
from ..risk_factors import BENCHMARK
from .engine import SHANGHAI
from . import cross_discovery, cross_history_window
from . import cross_effect, cross_enrollment, cross_environment, cross_forward_review, cross_hypothesis, cross_opening_log, cross_pnl, cross_research_feedback
from . import cross_alpha_evidence, cross_contributions, cross_daily_execution, cross_execution, cross_live, cross_managed, cross_screen, daily_python
from .cross_panel import CrossPanel
from .cross_protocol import (
    BRIEFS, CYCLE_INPUTS, ClockedProgram, CrossBatch, CrossProgram, DynamicProgram, author_dynamic,
    author_aligned, author_batch, author_discovery, choose_funding, review_batch,
)
from .cross_universe import DatedSelection
from .cross_signals import ClockedPanel, ResearchPanel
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
                   origin="Astra · 横截面收益机制", strategyCapital=True, dailyApprox=True, fillRaw=fill, fillCloses=fill_closes)
    return jobs.submit(request, f"cross-section:alpha-v2:{day}:{split}")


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


def waiting_child(db, parent, after, reason, cadence):
    request = dict(crossSection=True, alphaDiscovery=True, dailyApprox=True, strategyCapital=True,
                   origin="Astra · 截面收益机制复验", parentDiscovery=parent, followupHypothesis=reason,
                   holdoutAfter=after, researchDate=after, checkedDay=after,
                   minimumSessions={"DAILY": 10, "WEEKLY": 20, "MONTHLY": 45}[cadence])
    stamp = datetime.now(SHANGHAI).isoformat()
    key = f"cross-section:next-alpha:{parent}"
    db.execute("""INSERT OR IGNORE INTO paper_job(state,request,created,auto_key,log)
                  VALUES('QUEUED',?,?,?,?)""", (encoded(request), stamp, key, encoded(["已登记独立复验，先冻结新的投资规则"])))
    return db.execute("SELECT id FROM paper_job WHERE auto_key=?", (key,)).fetchone()[0]


def follow_discovery(jobs, parent, after=None):
    with jobs.lab.db() as db:
        db.execute("BEGIN IMMEDIATE")
        record = db.execute("""SELECT j.request,w.result FROM paper_job j JOIN paper_walk_result w ON j.id=w.job
            WHERE j.id=? AND j.state='DONE' AND json_extract(j.request,'$.alphaDiscovery')=1""", (parent,)).fetchone()
        if not record:
            raise ValueError("需要已完成的父研究")
        request, result = map(json.loads, record)
        earliest = max(request["researchDate"], datetime.now(SHANGHAI).date().isoformat())
        reason = next((row.get("nextHypothesis") or row.get("review") for row in result["studies"].values() if row.get("review")), None)
        if reason is None:
            raise ValueError("父研究尚缺少已归档的评议")
        return waiting_child(db, parent, max(after or earliest, earliest), reason, request["programs"][0]["cadence"])


def freeze_followup(jobs, job, request, invoke):
    parent = request["parentDiscovery"]
    with jobs.lab.db() as db:
        record = db.execute("""SELECT j.request,w.result FROM paper_job j
            JOIN paper_walk_result w ON w.job=j.id WHERE j.id=? AND j.state='DONE'""", (parent,)).fetchone()
        if not record:
            raise ValueError("需要已完成的父研究")
        original, result = map(json.loads, record)
        previous = original["programs"][0]
        evidence = result["discovery"]["development"]
        lessons_known = lessons(db, request["holdoutAfter"], before_job=job)
    parent_study = result["studies"][previous["family"]]
    earlier = [dict(job=parent, program=previous, nextHypothesis=request["followupHypothesis"],
                    review=parent_study.get("review"),
                    dailyMetrics={side: (parent_study.get("targetExecution") or parent_study.get("dailyExecution", {})).get("holdout", {}).get(side)
                                  for side in ("strategy", "control")}), *lessons_known]
    jobs.update(job, "CODING", "根据父研究证据先冻结独立复验策略")
    candidate = author_aligned(invoke, evidence["start"], request["minimumSessions"], evidence, earlier)
    if candidate.code.strip() == previous["code"].strip():
        raise ValueError("迭代研究返回了原冻结源码")
    frozen = datetime.now(SHANGHAI).isoformat()
    request.update(programFrozenAt=frozen, holdoutAfter=max(request["holdoutAfter"], frozen[:10]),
                   minimumSessions={"DAILY": 10, "WEEKLY": 20, "MONTHLY": 45}[candidate.cadence])
    persist_programs(jobs, job, request, [candidate])


def prepare_followup(jobs, job, request):
    today = datetime.now(SHANGHAI).date().isoformat()
    _, last = observed_window(jobs.lab.path.parent, today)
    after = request["holdoutAfter"]
    data = jobs.lab.index_store.research_prices({BENCHMARK}, after, last).get(BENCHMARK, {})
    fresh = sorted(day for day, bar in data.items() if day > after and valid_bar(bar, True))
    minimum = request["minimumSessions"]
    with jobs.lab.db() as db:
        if len(fresh) < minimum:
            request["checkedDay"] = today
            db.execute("""UPDATE paper_job SET request=?,state='WAITING_DATA',log=json_insert(log,'$[#]',?)
                          WHERE id=?""", (encoded(request), f"新留出段已有 {len(fresh)} 个收盘交易日，等待满 {minimum} 日", job))
            return False
        eligible = fresh[:max(40, minimum)]
        request.update(researchDate=eligible[-1], holdoutStart=eligible[0], validationSessions=len(eligible))
        db.execute("UPDATE paper_job SET request=? WHERE id=?", (encoded(request), job))
    return True


def observed_window(root, cutoff):
    path = root / DB_NAME
    if path.is_file():
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='valuation'").fetchone():
                raise ValueError("等待有日期的全市场估值档案")
            first, end = db.execute("SELECT min(day),max(day) FROM valuation WHERE day<=?", (cutoff,)).fetchone()
        if first:
            return first, end
    raise ValueError("等待有日期的全市场估值档案")


def selection_record(panel, candidate, selection, development, holdout):
    for phase in (development, holdout):
        for stamp, (weights, control) in phase["decisions"].items():
            selection.sessions[stamp].update(weights=weights, control=control)
    names = {code: panel.members[stamp][stock_key(code)]["name"]
             for stamp, session in selection.sessions.items() for code in session["candidates"]}
    return dict(mode=selection.mode, rule=candidate.screen.model_dump(), sessions=selection.sessions, names=names)


def run(jobs, job, request, invoke, program_type):
    if request.get("parentDiscovery"):
        if not request.get("programs"):
            freeze_followup(jobs, job, request, invoke)
        if not request.get("holdoutStart") and not prepare_followup(jobs, job, request):
            return
    revision = request.get("mechanismRevision")
    fresh = request.get("discoveryPlan")
    flow = cross_discovery.is_flow(request)
    day = request["researchDate"]
    dynamic = request.get("dynamicUniverse")
    managed = dynamic and request.get("portfolioAware")
    mode = request["direction"]["pool"] if dynamic else None
    daily = request.get("dailyApprox") or mode == "MARKET_DAILY"
    if request.get("dailyQuality") and not request.get("dailyTiming"):
        raise ValueError("选股质量输入仅供启用收盘择时的日频持仓研究")
    cycle = request.get("dailyCycle")
    if cycle is not None and (not isinstance(cycle, str) or cycle not in CYCLE_INPUTS or not request.get("dailyTiming")):
        raise ValueError("盈利、估值与再入场输入仅供启用收盘择时的日频持仓研究")
    if request.get("dailyTiming") and not (managed and mode == "MARKET_DAILY" and request.get("researchOnly")):
        raise ValueError("收盘择时输入仅供沪深日频持仓研究")
    discovery = request.get("alphaDiscovery")
    with jobs.lab.db() as db:
        saved = db.execute("SELECT result FROM paper_walk_result WHERE job=?", (job,)).fetchone()
    result = json.loads(saved[0]) if saved else dict(asOf=day, studies={})
    panel = None
    if dynamic:
        root = jobs.lab.path.parent
        panel = CrossPanel(root, jobs.lab.index_store, request["researchStart"], day)
        if len(panel.days) < 22:
            raise ValueError("动态股票池需要至少 12 个开发和 10 个检验交易日")
        locked = request.get("dailyWindow")
        if locked:
            cross_history_window.verify(request, panel)
        if fresh:
            cross_discovery.check_window(request, panel.days)
        if managed and daily and not request.get("personalStudy"):
            cross_environment.archive(root, panel)
        if not request.get("programs"):
            jobs.update(job, "CODING", "Astra 正在冻结全市场初筛条件、候选数量和组合规则")
            if locked:
                holdout = locked["holdoutDays"]
            elif revision:
                holdout = request["dynamicParent"]["program"]["holdoutDays"]
            else:
                holdout = min(80, max(10, len(panel.days) // 5))
            candidate = author_dynamic(invoke, request, panel.days[0], holdout)
            if locked:
                cross_history_window.verify_program(locked, candidate)
            persist_programs(jobs, job, request, [candidate])
        programs = [DynamicProgram.model_validate(request["programs"][0])]
        if locked:
            cross_history_window.verify_program(locked, programs[0])
        if fresh:
            cross_discovery.verify(request, programs[0])
    elif discovery:
        jobs.update(job, "DATA", "读取用于收益机制研究的有日期行情和财报")
        first, _ = observed_window(jobs.lab.path.parent, day)
        panel_type = ClockedPanel if daily else ResearchPanel
        panel = panel_type(jobs.lab.path.parent, jobs.lab.index_store, first, day)
        dev = [d for d in panel.days if d < request["holdoutStart"]]
        hold = [d for d in panel.days if d >= request["holdoutStart"]]
        if len(dev) < 20 or not 10 <= len(hold) <= 80:
            raise ValueError("需要至少 20 个开发交易日和 10 至 80 个留出交易日")
        evidence = result.setdefault("discovery", {})
        if "development" not in evidence:
            jobs.update(job, "DATA", "计算开发段 5／20／60 日因子预测力与市场状态")
            evidence["development"] = cross_alpha_evidence.investigate(panel, dev, aligned=True) if daily else (
                cross_alpha_evidence.investigate(panel, dev)
            )
            with jobs.lab.db() as db:
                save(db, job, result)
        if not request.get("programs"):
            jobs.update(job, "CODING", "Astra 正在用开发段证据提出一个可证伪的完整策略")
            with jobs.lab.db() as db:
                earlier = lessons(db, hold[0], before_job=job)
                parent = request.get("parentDiscovery")
                if parent:
                    entry = db.execute("SELECT request FROM paper_job WHERE id=?", (parent,)).fetchone()
                    previous_program = json.loads(entry[0])["programs"][0]
                    earlier.insert(0, dict(job=parent, program=previous_program, nextHypothesis=request["followupHypothesis"]))
            if daily:
                from .a06_regime import FILE
                from .alpha_daily import get
                a06_evidence = get(jobs.lab.path.parent / FILE, {})
                if a06_evidence.get("asOf", "9999") < hold[0]:
                    earlier.append(dict(a06=a06_evidence))
            author = author_aligned if daily else author_discovery
            candidate = author(invoke, dev[0], len(hold), evidence["development"], earlier)
            if parent and candidate.code.strip() == previous_program["code"].strip():
                raise ValueError("迭代研究返回了原冻结源码")
            persist_programs(jobs, job, request, [candidate])
        model = ClockedProgram if daily else CrossProgram
        programs = [model.model_validate(request["programs"][0])]
        if request.get("programFrozenAt"):
            programs = [programs[0].model_copy(update={"holdoutDays": len(hold)})]
        if "holdout" not in evidence:
            jobs.update(job, "VALIDATING", "策略源码已冻结，计算留出段预测力")
            evidence["holdout"] = cross_alpha_evidence.investigate(panel, hold, aligned=True) if daily else (
                cross_alpha_evidence.investigate(panel, hold)
            )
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
    if revision:
        from . import cross_revision
        frozen = cross_revision.verify_parent(jobs, request, pinned_image, programs[0])
    result["image"] = pinned_image
    funding = result.get("funding", {})
    tape = None
    if dynamic:
        funding[programs[0].family] = request["funding"]
        result["funding"] = funding
        if not daily and not managed:
            tape = cross_execution.ArchivedTape(root, panel.days[0], panel.days[-1])
    elif request.get("strategyCapital") and panel:
        if not panel.days:
            raise ValueError("缺少研究区间的指数收盘和交易日")
        tape = cross_execution.ArchivedTape(jobs.lab.path.parent, panel.days[0], panel.days[-1])
        if not funding:
            jobs.update(job, "DATA", "根据目标权重与整手预算确定虚拟研究本金")
            funding = choose_funding(invoke, funding_inputs(panel, programs, tape, pinned_image, daily))
            result["funding"] = funding
            with jobs.lab.db() as db:
                save(db, job, result)
    original = request["dynamicParent"]["program"] if request.get("revisionTrigger") else None
    for candidate in programs:
        if candidate.family in result["studies"]:
            continue
        jobs.update(job, "DEVELOPMENT", "运行日频开发段与时间留出检验 · " + candidate.name)
        row = {k: v for k, v in candidate.model_dump(mode="json").items() if k != "code"}
        if dynamic:
            row["source"] = request.get("researchSource", {}).get("url")
            if request.get("dynamicParent"):
                parent = request["dynamicParent"]
                row["revisionOf"] = {k: parent[k] for k in ("job", "version", "through") if k in parent}
                row["revisionOf"]["comparison"] = request["direction"]["comparison"]
                if original:
                    row["revisionOf"]["trigger"] = request["revisionTrigger"]
        elif not discovery:
            row["source"] = BRIEFS[candidate.family][0]
        terms = funding.get(candidate.family)
        if terms:
            row["funding"] = terms
        try:
            with PythonStrategy(candidate.code, pinned_image) as runtime:
                options = {"aligned": True} if daily or dynamic else {}
                if dynamic:
                    selection = DatedSelection(root, candidate.screen, mode)
                    options["selection"] = selection
                amounts = (terms["amount"],) if terms else ()
                if managed:
                    row["portfolioAware"] = True
                    context = PythonStrategy(original["code"], pinned_image) if original else nullcontext()
                    with context as baseline:
                        if flow:
                            from . import cross_mechanism_study
                            cross_mechanism_study.verify_dates(panel, candidate, day)
                            development, holdout, execution, row["validation"] = cross_mechanism_study.evaluate(
                                panel, candidate, runtime, terms["amount"], selection, "inflow", day, True,
                                freeze_inputs=True)
                        elif revision:
                            development, holdout, execution, row["validation"] = cross_revision.replay(
                                panel, candidate, runtime, baseline, request, selection, parent=frozen)
                        else:
                            review_dates = None
                            settings = {}
                            if daily and request.get("dailyPython") and not request.get("personalStudy"):
                                if request.get("researchSdk") == 5:
                                    review_dates = cross_daily_execution.ResearchActions(jobs.lab, panel.days)
                                elif fresh:
                                    from .cross_decay_recheck import EmptyDates
                                    review_dates = EmptyDates(jobs.lab, panel.days)
                                if review_dates:
                                    settings["action_review"] = review_dates
                            if not fresh:
                                settings.update(fill=request.get("fillRaw", False), baseline=baseline,
                                                timing=request.get("dailyTiming", False),
                                                daily_quality=request.get("dailyQuality", False),
                                                daily_cycle=request.get("dailyCycle"))
                            development, holdout, execution = cross_managed.evaluate(
                                panel, candidate, runtime, terms["amount"], selection, **settings)
                            if review_dates:
                                row["actionReview"] = dict(confirmed=review_dates.confirmed,
                                                           unresolved=sorted(set(review_dates.unresolved)))
                    if original and all(execution[p].get("matchesOriginalControl") for p in ("development", "holdout")):
                        row["replicatesControl"] = True
                    row["dailyExecution" if daily and not revision and not flow else "execution"] = execution
                else:
                    development, holdout = cross_screen.evaluate(panel, candidate, runtime, *amounts, **options)
            if dynamic:
                row["selection"] = selection_record(panel, candidate, selection, development, holdout)
            if daily and terms and not managed:
                jobs.update(job, "VALIDATING", "按官方日线开盘、整手及费用回放 · " + candidate.name)
                row["dailyExecution"] = cross_daily_execution.evaluate(
                    jobs.lab.path.parent, panel, dict(development=development, holdout=holdout), terms["amount"], target_aware=True
                )
            row.update(development=development, holdout=holdout)
            if fresh:
                cross_discovery.attach(request, row)
                if request.get("independentDaily"):
                    row["stability"] = cross_enrollment.stability(row)
            if cross_effect.supported(request):
                row["revisionEffect"] = cross_effect.report(request, row, runtime.revision_checks)
                row["revisionEffect"]["created"] = datetime.now(SHANGHAI).isoformat()
            if revision:
                cross_revision.audit(frozen, row, request)
            elif request.get("revisionPlan"):
                cross_hypothesis.attach(request, row)
            if not managed and terms and (not daily or request.get("fillRaw") or request.get("fillCloses")):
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
            if revision and isinstance(exc, cross_revision.IncompleteRevision):
                if cross_revision.defer_missing_data(jobs, job, request, exc, datetime.now(SHANGHAI)):
                    return
            jobs.update(job, "DEBUG", f"{candidate.name} · {str(exc)[:300]}")
            if dynamic:
                raise
            row["error"] = str(exc)[:400]
        with jobs.lab.db() as db:
            row["versions"] = []
            result["studies"][candidate.family] = row
            save(db, job, result)
    if revision:
        cross_revision.verify_comparison(frozen, result["studies"][programs[0].family])
    jobs.update(job, "ASSESS", "Astra 正在评议冻结策略的留出证据")
    review_options = {"iterate": True} if daily and not dynamic else {}
    choices = review_batch(invoke, result["studies"], evidence=result.get("discovery"), **review_options)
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
            if dynamic:
                if request.get("independentDaily") and not row.get("stability", {}).get("eligible"):
                    row["tierReasons"] = row.get("stability", {}).get("reasons") or ["缺少独立分段检验"]
                    continue
                if reason := cross_effect.untested_reason(row):
                    row["tierReasons"] = [reason]
                    continue
                if fresh and any("reason" in row["discoveryTest"][p] for p in cross_effect.PHASES):
                    row["tierReasons"] = ["新策略的两段扣费对照尚未完整核验"]
                    continue
                executable = row.get("dailyExecution" if daily and not revision and not flow else "execution", {}).get("holdout", {})
                if revision:
                    row["validation"]["revision"]["observe"] = review.observe
                    row["tierReasons"] = cross_enrollment.assess(row)[1]
                if (not request.get("researchOnly") and not row.get("replicatesControl")
                        and review.observe and row["holdout"]["distinctDecisions"]
                        and all(executable.get(arm, {}).get("fills") for arm in ("strategy", "control"))):
                    if managed and mode == "MARKET_DAILY":
                        row["paperTier"], row["tierReasons"] = cross_enrollment.assess(row)
                        if not row["paperTier"]:
                            continue
                    row["versions"] = publish(jobs, db, job, candidate, pinned_image, row, program_type,
                                              paired=True, original=original,
                                              **({"origin": request["origin"]} if revision else {}))
            elif daily:
                expected = row.get("dailyExecution", {}).get("holdout", {})
                if (review.observe and row["holdout"]["distinctDecisions"]
                        and all(expected.get(arm, {}).get("fills") for arm in ("strategy", "control"))):
                    row["versions"] = publish(jobs, db, job, candidate, pinned_image, row, program_type, paired=True)
                if review.nextHypothesis:
                    row["nextHypothesis"] = review.nextHypothesis
                    row["followupJob"] = waiting_child(db, job, max(day, datetime.now(SHANGHAI).date().isoformat()),
                                                       review.nextHypothesis, candidate.cadence)
            elif not discovery and (requested or valid_observation):
                row["versions"] = publish(jobs, db, job, candidate, pinned_image, row, program_type)
        save(db, job, result)
        count = sum(bool(row["versions"]) for row in result["studies"].values())
        db.execute("""UPDATE paper_job SET state='DONE',log=json_insert(log,'$[#]',?) WHERE id=?""",
                   (f"{len(programs)} 套策略完成研究，{count} 套进入独立前向观察", job))


def persist_programs(jobs, job, request, programs):
    if request.get("discoveryPlan"):
        cross_discovery.validate(request, programs[0])
    request["programs"] = [p.model_dump(mode="json") for p in programs]
    if request.get("discoveryPlan"):
        cross_discovery.freeze(request)
    if request.get("revisionPlan"):
        request["revisionPlan"]["frozenAt"] = datetime.now(SHANGHAI).isoformat()
    with jobs.lab.db() as db:
        if db.execute("UPDATE paper_job SET request=? WHERE id=?", (encoded(request), job)).rowcount != 1:
            raise ValueError("未找到待冻结的研究任务")


def funding_inputs(panel, programs, tape, image, daily=False):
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
        if weights and daily:
            try:
                from .alpha_forward_prices import equity_closes
                raw = equity_closes(tape.root, day)
            except (ProviderError, OSError):
                raw = {}
        else:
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


def audit_daily(jobs, job, family, *, retry=False, target_aware=False):
    section = "targetExecution" if target_aware else "dailyExecution"
    with jobs.lab.db() as db:
        record = db.execute("""SELECT w.result FROM paper_job j JOIN paper_walk_result w ON j.id=w.job
            WHERE j.id=? AND j.state='DONE' AND json_extract(j.request,'$.crossSection')=1""", (job,)).fetchone()
    if not record:
        raise ValueError("等待日频策略研究完成")
    original = json.loads(record[0])
    row = original["studies"].get(family, {})
    previous = row.get(section)
    if previous and (not retry or not previous.get("unavailableDates")):
        return previous
    if not row.get("funding") or not row.get("holdout", {}).get("decisions"):
        raise ValueError("该研究没有冻结的两组权重和虚拟本金")
    phases = {name: row[name] for name in ("development", "holdout")}
    index = {day: price for phase in phases for day, price in row["execution"][phase]["indexCurve"].items()}
    result = cross_daily_execution.evaluate(jobs.lab.path.parent, SimpleNamespace(index=index),
                                            phases, row["funding"]["amount"], target_aware=target_aware)
    first, last = phases["development"]["start"], phases["holdout"]["end"]
    panel = CrossPanel(jobs.lab.path.parent, jobs.lab.index_store, first, last)
    result["alignedSignal"] = {name: cross_screen.align_frozen(panel, sample) for name, sample in phases.items()}
    with jobs.lab.db() as db:
        db.execute("BEGIN IMMEDIATE")
        latest = json.loads(db.execute("SELECT result FROM paper_walk_result WHERE job=?", (job,)).fetchone()[0])
        latest_study = latest["studies"][family]
        current = latest_study.get(section)
        if current and (not retry or len(current["unavailableDates"]) <= len(result["unavailableDates"])):
            return current
        if any(latest_study[name]["decisions"] != sample["decisions"] for name, sample in phases.items()):
            raise ValueError("冻结决策在回放期间更新")
        latest_study[section] = result
        save(db, job, latest)
    return result


def audit_residual(jobs, day):
    root = jobs.lab.path.parent
    first, _ = observed_window(root, day)
    panel = ResearchPanel(root, jobs.lab.index_store, first, day)
    days = [panel.residual_coverage(d) for d in panel.days]
    from .alpha_daily import save as archive
    result = dict(asOf=day, days=days)
    archive(root / "residual-coverage-audit.json", result)
    return result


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
                         for leg in ("strategy", "control")},
             daily={leg: {k: (row.get("targetExecution") or row.get("dailyExecution", {})).get("holdout", {}).get(leg, {}).get(k)
                          for k in ("net", "fees", "fills", "observedOpening", "requested", "meanExposure", "meanDeviation")}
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
        model = ClockedProgram if request.get("dailyApprox") else CrossProgram
        candidate = model.model_validate(request["programs"][0])
        row = result["studies"][candidate.family]
        if row["versions"]:
            return row["versions"]
        if not (row.get("execution", {}).get("holdout") or row.get("dailyExecution", {}).get("holdout")):
            raise ValueError("新研究缺少冻结权重的整手回放")
        row["versions"] = publish(jobs, db, job, candidate, result["image"], row, program_type, paired=True)
        save(db, job, result)
        db.execute("UPDATE paper_job SET log=json_insert(log,'$[#]',?) WHERE id=?",
                   ("已独立开启同本金策略和对照两组前向观察", job))
        return row["versions"]


def publish(jobs, db, job, candidate, image, evidence, program_type, *, paired=False, opened_at=None, original=None,
            origin="Astra · 日频策略研究"):
    # The hash identifies the pinned programme and research result. Prospective inputs are dated separately.
    digest = hashlib.sha256(encoded([candidate.model_dump(mode="json"), evidence]).encode()).hexdigest()
    ids = []
    terms = evidence.get("funding")
    capitals = (terms["amount"],) if terms else daily_python.LEGACY_CAPITALS
    variants = ((capitals[0], False), (capitals[0], True)) if paired else ((capital, False) for capital in capitals)
    for capital, control in variants:
        suffix = " · 对照" if control else ""
        reference = original if control else None
        leg_program = DynamicProgram.model_validate(reference) if reference else candidate
        rule = program_type(name=(leg_program.name + suffix + " · " + capital_title(capital))[:100],
                            code=leg_program.code, hypothesis=leg_program.hypothesis, factor=leg_program.adaptation)
        request = dict(pool="COHORT", source="沪深每日估值证券名单", codes=[], capital=capital,
                       origin=origin, autoStart=False, crossCadence=candidate.cadence,
                       strategyCapital=bool(terms))
        if isinstance(candidate, DynamicProgram):
            mode = evidence["selection"]["mode"]
            signal = cross_live.DATED_INPUTS.get(evidence.get("validation", {}).get("mechanism"))
            if signal:
                request["crossSignalSet"] = signal
            parent = evidence.get("revisionOf", {}).get("version")
            if parent:
                request["parent"] = parent
            if reference:
                request["crossParentControl"] = True
            request.update(crossUniverse=candidate.screen.model_dump(), crossUniverseMode=mode,
                           crossControl=control, crossPortfolioAware=bool(evidence.get("portfolioAware")),
                           crossTargetExecution=mode == "MARKET_DAILY" or bool(evidence.get("portfolioAware")))
        elif paired:
            request.update(crossSignalSet="ALPHA_V2" if isinstance(candidate, ClockedProgram) else "ALPHA_V1",
                           crossControl=control, crossTargetExecution=isinstance(candidate, ClockedProgram))
        metadata = {k: v for k, v in evidence.items() if k != "versions"}
        summary = dict(engine="DAILY_CROSS_SECTION_SCREEN_V1", crossResearch=metadata, curve=[])
        daily = evidence.get("dailyExecution", {}).get("holdout")
        executable = daily or evidence.get("execution", {}).get("holdout")
        if executable:
            leg = executable["control" if control else "strategy"]
            engine = (evidence["dailyExecution"].get("method", "TDX_DAILY_OPEN_V1") if daily
                      else "DAILY_CROSS_SECTION_EXECUTION_V2")
            summary.update(engine=engine, fills=leg["fills"],
                           fees=leg["fees"], trades=executable["controlOrders" if control else "orders"],
                           curve=[dict(at=day + "T15:00:00+08:00", equity=(base if control else main) * capital,
                                       control=(main if control else base) * capital,
                                       benchmark=executable["indexCurve"][day] * capital)
                                  for day, main, base in executable["curve"]])
        key = f"cross-section:{job}:{candidate.family}:{capital}" + (":control" if control else "")
        version = jobs.insert_version(db, key, request, rule, image, digest, summary)
        jobs.lab.open_account(db, version, jobs.lab.spec(db, version), started=opened_at)
        ids.append(dict(id=version, capital=capital, **({"control": control} if paired else {})))
    if evidence.get("paperTier"):
        cross_enrollment.bind_pair(db, job, candidate.family, evidence["paperTier"], ids)
        db.executemany("UPDATE paper_account SET status='等待首次收盘决策' WHERE id=?", [(leg["id"],) for leg in ids])
    return ids


def selection_day(jobs, job, family, day):
    """Return one archived shortlist, without recomputing it from a later market snapshot."""
    if not job or not family or not day:
        raise ValueError("请选择研究任务、策略和选股日期")
    with jobs.lab.db() as db:
        row = db.execute("""SELECT w.result FROM paper_job j JOIN paper_walk_result w ON j.id=w.job
            WHERE j.id=? AND json_extract(j.request,'$.crossSection')=1""", (job,)).fetchone()
    studies = json.loads(row[0]).get("studies", {}) if row else {}
    selection = studies.get(family, {}).get("selection") or {}
    session = selection.get("sessions", {}).get(day)
    if session is None:
        raise ValueError("所选研究没有该日的冻结选股名单")
    names = selection.get("names", {})
    codes = set(session["candidates"])
    for side in ("weights", "control"):
        codes.update(code for code, weight in (session.get(side) or {}).items() if weight and weight > 0)
    return dict(day=day, session=session, names={code: names[code] for code in codes if code in names})


def dated_plan(books):
    """Never compare a freshly frozen decision to the other account's previous order."""
    version, book = books.get(False, (None, {}))
    current = book.get("signalEvidence")
    plan = book.get("crossPlan")
    if not current or not plan or current["day"] != plan.get("asOf"):
        return None
    latest = dict(current, version=version, targetDay=plan["day"], weights=book.get("crossTargets"))
    peer, other = books.get(True, (None, {}))
    opposite = other.get("crossPlan") or {}
    if (current == other.get("signalEvidence") and opposite.get("asOf") == plan["asOf"]
            and opposite.get("day") == plan["day"] and other.get("crossTargets") is not None):
        latest["control"] = dict(version=peer, weights=other["crossTargets"])
    return latest


def reports(jobs, selected_job=None):
    from . import cross_comparison, cross_trial_report
    from .a06_regime import FILE
    from .alpha_daily import get

    a06_regime = get(jobs.lab.path.parent / FILE)
    with jobs.lab.db() as db:
        jobs.schema(db)
        review_at = datetime.now(SHANGHAI)
        campaigns = db.execute("""SELECT j.id,j.state,j.request,j.log,w.result FROM paper_job j
            LEFT JOIN paper_walk_result w ON j.id=w.job
            WHERE j.id IN (SELECT id FROM paper_job WHERE json_extract(request,'$.crossSection')=1
                           ORDER BY id DESC LIMIT 5)
               OR j.id IN (SELECT max(id) FROM paper_job WHERE auto_key GLOB 'daily-candidate:*'
                           AND state='DONE' GROUP BY json_extract(request,'$.researchSource.id')
                           ORDER BY max(id) DESC LIMIT 9)
               OR (json_extract(j.request,'$.dynamicUniverse')=1 AND j.id IN
                   (SELECT id FROM paper_job WHERE json_extract(request,'$.dailyPython')=1 ORDER BY id DESC LIMIT 12))
               OR (json_extract(j.request,'$.portfolioAware')=1 AND j.id IN
                   (SELECT CAST(substr(v.fingerprint,length('cross-section:')+1) AS INTEGER) AS parent
                    FROM paper_version v JOIN paper_account a ON a.id=v.id
                    WHERE v.fingerprint GLOB 'cross-section:*:control' AND a.lifecycle='RUNNING'
                    ORDER BY v.id DESC LIMIT 24))
               OR (j.id IN (?,?) AND json_extract(j.request,'$.crossSection')=1)
            ORDER BY j.id DESC""", (selected_job, cross_comparison.latest_job(jobs.lab.path.parent))).fetchall()
        rows = []
        for campaign in campaigns:
            data = json.loads(campaign["result"] or "{}")
            request = json.loads(campaign["request"])
            studies = list(data.get("studies", {}).values())
            a06 = data.get("discovery", {}).get("a06")
            if a06 and a06_regime:
                a06["regime"] = a06_regime
                a06_regime = None
            for study in studies:
                cross_discovery.annotate(study)
                if (request.get("dailyPython") and study.get("portfolioAware") and not request.get("personalStudy")
                        and "stability" not in study and (study.get("dailyExecution") or study.get("validation"))):
                    study["stability"] = cross_enrollment.stability(study)
                if study.get("actionReview"):
                    review = study.pop("actionReview")
                    study["actionCoverage"] = dict(confirmed=len(review["confirmed"]), unresolved=len(review["unresolved"]))
                revision = study.get("revisionOf")
                if revision and "revisionEffect" not in study and cross_effect.supported(request):
                    extra = cross_effect.supplement(jobs.lab.path.parent, campaign["id"],
                                                    campaign["request"], campaign["result"])
                    if extra:
                        study["revisionEffect"] = extra
                if not study.get("versions") and (reason := cross_effect.untested_reason(study)):
                    study["tierReasons"] = list(dict.fromkeys([*study.get("tierReasons", []), reason]))
                if revision and revision.get("job") and not revision.get("through"):
                    revision["through"] = parent_through(db, revision["job"])
                if study.get("portfolioAware"):
                    if (campaign["state"] == "DONE" and study.get("dailyExecution")
                            and not request.get("personalStudy") and not study.get("revisionTest")
                            and not request.get("discoveryPlan")):
                        study["researchObservations"] = cross_research_feedback.desk_observations(
                            campaign["id"], study, request.get("capital"), review_at
                        )
                    if cross_trial_report.path_for(jobs.lab.path.parent, campaign["id"]).is_file():
                        study["hasTrial"] = True
                    comparison = cross_comparison.summary(jobs.lab.path.parent, campaign["id"], request)
                    if comparison:
                        study["variantStudy"] = comparison
                selection = study.get("selection")
                if study.get("portfolioAware") and len(study["versions"]) == 2:
                    if not request.get("personalStudy"):
                        study["forwardReview"] = cross_forward_review.review(
                            db, jobs.lab.index_store, campaign["id"], study, review_at)
                        audits = [cross_opening_log.latest(db, v["id"], review_at) for v in study["versions"]]
                        if any(audits):
                            study["forwardReview"]["opening"] = [item for item in audits if item]
                        missed = cross_opening_log.last_missed(db, study["versions"], review_at)
                        if missed:
                            study["forwardReview"]["lastMissedOpening"] = missed
                    study["forwardContributions"] = cross_contributions.compact(
                        cross_contributions.forward(db, study["versions"], attribution=not request.get("personalStudy")),
                        selection["names"]
                    )
                if selection:
                    # Full-market lists span thousands of stocks per day. Keep only the index here.
                    study["selection"] = dict(mode=selection["mode"], rule=selection["rule"],
                                              days=sorted(selection["sessions"], reverse=True))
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
                        primary = (study.get("dailyExecution") or study.get("execution") or {}).get(phase)
                        if primary and primary.get("curve"):
                            if study.get("portfolioAware") and not request.get("personalStudy"):
                                primary["pnlAttribution"] = cross_pnl.historical(primary)
                            primary["returnSeries"] = return_series(primary)
                        for kind in ("execution", "dailyExecution", "targetExecution"):
                            executable = study.get(kind, {}).get(phase)
                            if executable:
                                trim_execution(executable)
                                if selection and "contributions" in executable:
                                    executable["contributions"] = cross_contributions.compact(
                                        executable["contributions"], selection["names"]
                                    )
                            aligned = study.get(kind, {}).get("alignedSignal", {}).get(phase)
                            if aligned:
                                aligned.pop("curve", None)
                versions, books = [], {}
                for version in study["versions"]:
                    account = db.execute("SELECT started,lifecycle,status,book FROM paper_account WHERE id=?",
                                         (version["id"],)).fetchone()
                    if account:
                        book = json.loads(account["book"])
                        plan = book.get("crossPlan")
                        versions.append(dict(version, started=account["started"], lifecycle=account["lifecycle"],
                                             status=account["status"], plan=plan, exposure=book.get("crossRealized")))
                        if study.get("validation"):
                            books[bool(version.get("control"))] = (version["id"], book)
                if study.get("validation"):
                    latest = dated_plan(books)
                    if latest:
                        study["validation"]["latest"] = latest
                    study["hasTrial"] = True
                    study["validation"]["forward"] = cross_trial_report.prospective_validation(
                        db, versions, jobs.lab.index_store)
                study["forward"] = daily_python.forward_pair(db, versions, jobs.lab.index_store)
                study["versions"] = versions
            rows.append(dict(id=campaign["id"], state=campaign["state"],
                             day=request["researchDate"], sourceJob=request.get("sourceJob"), parentDiscovery=request.get("parentDiscovery"),
                             referenceJob=request.get("referenceJob"), studies=studies,
                             **({"dailyWindow": request["dailyWindow"]} if request.get("dailyWindow") else {}),
                             **({"discoveryPlan": cross_discovery.public(request)} if request.get("discoveryPlan") else {}),
                             discovery=data.get("discovery"),
                             message=(json.loads(campaign["log"]) or ["等待日频研究"])[-1]))
    return rows


def parent_through(db, job):
    row = db.execute("SELECT json_extract(request,'$.researchDate') FROM paper_job WHERE id=?", (job,)).fetchone()
    return row[0] if row else None


def return_series(sample):
    """Bound the desk payload while keeping both endpoints and the original trading dates."""
    curve = sample["curve"]
    limit = 120
    if len(curve) > limit:
        curve = [curve[round(i * (len(curve) - 1) / (limit - 1))] for i in range(limit)]
    index = sample.get("indexCurve") or {}
    main = sample["strategy"].get("net") is not None
    control = sample["control"].get("net") is not None

    def change(nav):
        return round(nav - 1, 8) if nav is not None else None

    return [[day, change(a) if main else None, change(b) if control else None, change(index.get(day))]
            for day, a, b in curve]


def trim_execution(sample):
    for side in ("tradeReview", "controlReview"):
        for field in ("trades", "switches"):
            sample.get(side, {}).pop(field, None)
    for key in ("curve", "orders", "controlOrders", "indexCurve", "lotDecisions", "positionLedger"):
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
    parser.add_argument("--follow-discovery", type=int, metavar="JOB", help="登记旧研究的一次新日期复验")
    parser.add_argument("--audit-residual", action="store_true", help="按日期诊断残差样本的行情、行业与风格缺口")
    parser.add_argument("--a06-study", action="store_true", help="研究 A06 市场条件与开盘修复")
    parser.add_argument("--retry-daily", action="store_true", help="重试旧回放中缺失的日线日期")
    parser.add_argument("--target-aware", action="store_true", help="按实际开盘整手配平，允许到下一开盘继续剩余目标")
    parser.add_argument("--audit-daily", type=int, metavar="JOB", help="冻结权重的官方日线开盘整手回放")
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
    if args.follow_discovery:
        print(encoded(dict(jobId=follow_discovery(lab.jobs, args.follow_discovery))))
    elif args.audit_residual:
        from ..snapshot_store import SnapshotStore
        lab.index_store = SnapshotStore(args.data_dir / "market-data-snapshots.db")
        print(encoded(audit_residual(lab.jobs, str(args.date or day))))
    elif args.a06_study:
        from .a06_regime import run as study_a06
        print(encoded(study_a06(args.data_dir, str(args.date or day))))
    elif args.audit_daily:
        from ..snapshot_store import SnapshotStore
        lab.index_store = SnapshotStore(args.data_dir / "market-data-snapshots.db")
        audit = audit_daily(lab.jobs, args.audit_daily, args.family, retry=args.retry_daily, target_aware=args.target_aware)
        for phase in ("development", "holdout"):
            trim_execution(audit[phase])
            if phase in audit.get("alignedSignal", {}):
                audit["alignedSignal"][phase].pop("curve", None)
        print(encoded(audit))
    elif args.observe_discovery:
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
