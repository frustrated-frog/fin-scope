"""Replay frozen daily candidates and optionally register an independent paper pair."""
from argparse import ArgumentParser
from datetime import date, datetime, timedelta
import hashlib
import json
from pathlib import Path

from ..forecast.trading_calendar import consecutive_observed_sessions, previous_session
from ..snapshot_store import SnapshotStore
from . import cross_candidates, cross_enrollment, cross_job, cross_managed
from .cross_panel import CrossPanel
from .cross_protocol import BRIEFS, DynamicProgram
from .cross_universe import DatedSelection
from .daily_python import Direction
from .engine import SHANGHAI
from .lab import PaperLab
from .python_runtime import PythonStrategy, image_id
from .research import Program

SOURCES = {
    "leader": "https://www.aqr.com/Insights/Research/Journal-Article/Do-Industries-Explain-Momentum",
    "recovery": "https://www.nber.org/papers/w17653",
    "disclosure": BRIEFS["DISCLOSURE"][0],
}
CAPITAL = 10000


def load_candidate(lab, key, parent):
    if key != "buffer":
        if parent is not None:
            raise ValueError("仅弱市预算方案需要指定原研究")
        return cross_candidates.candidates()[key]
    with lab.db() as db:
        source = db.execute("SELECT request FROM paper_job WHERE id=? AND state='DONE'", (parent,)).fetchone()
    request = json.loads(source["request"]) if source else {}
    if (not request.get("portfolioAware") or request.get("direction", {}).get("pool") != "MARKET_DAILY"
            or len(request.get("programs", [])) != 1 or request.get("capital") != CAPITAL
            or request.get("dailyTiming")):
        raise ValueError("需指定单一、同本金、标准日频持仓策略的已完成研究")
    return cross_candidates.buffered(DynamicProgram.model_validate(request["programs"][0]))


def concerns(study):
    return cross_enrollment.assess(study)[1]


def evaluate(lab, key, parent, end):
    program = load_candidate(lab, key, parent)
    start = str(program.start)
    root = lab.path.parent
    panel = CrossPanel(root, lab.index_store, start, end)
    days = list(map(date.fromisoformat, panel.days))
    if (not days or days[0] != program.start or str(days[-1]) != end
            or any(not panel.members.get(d) for d in panel.days)
            or not all(consecutive_observed_sessions(a, b) for a, b in zip(days, days[1:]))):
        raise ValueError("研究区间的指数或每日证券名单缺失")
    selection = DatedSelection(root, program.screen, "MARKET_DAILY")
    image = image_id()
    with PythonStrategy(program.code, image) as runtime:
        development, holdout, execution = cross_managed.evaluate(panel, program, runtime, CAPITAL, selection)
    if set(selection.sessions) != set(panel.days):
        raise ValueError("存在无可用收盘数据的交易日")
    plan = program.model_dump(mode="json")
    funding = dict(amount=CAPITAL, reason="主策略和对照各用一万元，独立核算整手成交和费用。")
    study = {k: v for k, v in plan.items() if k != "code"}
    study.update(portfolioAware=True, source=SOURCES.get(key), funding=funding, versions=[],
                 development=development, holdout=holdout, dailyExecution=execution,
                 selection=cross_job.selection_record(panel, program, selection, development, holdout))
    if parent:
        with lab.db() as db:
            study["revisionOf"] = dict(job=parent, through=cross_job.parent_through(db, parent),
                                       comparison=program.controlDescription)
    issues = concerns(study)
    note = "、".join(issues) if issues else "两段扣费盈利并领先对照，留出期跑赢沪深300。"
    trade = execution["development"]["tradeReview"]
    if "closed" in trade:
        note += (f" 开发期清仓 {trade['closed']} 笔，收盘从未盈利且亏损 {trade['lossFromEntry']} 笔，"
                 f"盈利转亏 {trade['turnedLoss']} 笔，清仓净额 {trade['closedNet']:.2f} 元。")
    if parent:
        note += " 原检验期曾用于比较方案，不能视作独立新样本。"
    study["review"] = note
    result = dict(asOf=end, image=image, funding={program.family: funding}, studies={program.family: study})
    return research_request(program, key, end, funding), result


def research_request(program, key, end, funding):
    mechanism = {"leader": "行为偏差", "recovery": "资金行为", "disclosure": "信息优势", "buffer": "风险溢价"}
    direction = Direction(mechanism=mechanism[key], pool="MARKET_DAILY", sourceId=key, baseVersion=0,
                          comparison=program.controlDescription, hypothesis=program.hypothesis,
                          falsifier=program.falsifier, funding=dict(capital=CAPITAL, reason=funding["reason"]))
    return dict(crossSection=True, dynamicUniverse=True, portfolioAware=True, strategyCapital=True,
                researchSdk=5, origin="Codex · 日频候选策略", researchDate=end, researchStart=str(program.start),
                capital=CAPITAL, funding=funding, autoStart=False, programs=[program.model_dump(mode="json")],
                direction=direction.model_dump(),
                researchSource=dict(id=key, title=program.name, url=SOURCES.get(key),
                                    kind="历史回测" if key == "buffer" else "论文方法", idea=program.hypothesis))


def candidate_key(request):
    return "daily-candidate:" + hashlib.sha256(cross_job.encoded(request).encode()).hexdigest()


def publish_candidate(lab, db, job, request, result):
    if (request.get("researchOnly") or request.get("dailyTiming") or not request.get("portfolioAware")
            or request.get("direction", {}).get("pool") != "MARKET_DAILY" or len(request["programs"]) != 1):
        raise ValueError("仅支持允许模拟的单一日频持仓研究")
    program = DynamicProgram.model_validate(request["programs"][0])
    row = result["studies"][program.family]
    if result["asOf"] != request["researchDate"] or row["holdout"]["end"] != result["asOf"]:
        raise ValueError("归档日期不一致")
    if row["dailyExecution"].get("unavailableDates"):
        raise ValueError("日线行情不全，请补齐后重跑")
    tier, reasons = cross_enrollment.assess(row)
    if row["versions"]:
        if not tier or row.get("paperTier", tier) != tier:
            raise ValueError("已有模拟账户，不能变更分组")
        cross_enrollment.bind_pair(db, job, program.family, tier, row["versions"])
        if row.get("paperTier"):
            return row
    row.update(paperTier=tier, tierReasons=reasons)
    if tier and not row["versions"]:
        row["versions"] = cross_job.publish(lab.jobs, db, job, program, result["image"], row, Program,
                                            paired=True, origin=request["origin"])
    cross_job.save(db, job, result)
    label = {cross_enrollment.PaperTier.CORE: "核心模拟", cross_enrollment.PaperTier.EXPLORATORY: "探索模拟"}
    note = label[tier] + " · 主策略和对照独立核算" if tier else "仅历史回测"
    db.execute("UPDATE paper_job SET log=json_insert(log,'$[#]',?) WHERE id=?", (note, job))
    return row


def register(lab, request, result):
    """A complete study, both versions and both new books become visible in one transaction."""
    key = candidate_key(request)
    with lab.db() as db:
        lab.jobs.schema(db)
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute("SELECT id FROM paper_job WHERE auto_key=?", (key,)).fetchone()
        if previous:
            return previous["id"]
        job = db.execute("INSERT INTO paper_job(state,request,created,auto_key,log) VALUES('DONE',?,?,?,'[]')",
                         (cross_job.encoded(request), datetime.now(SHANGHAI).isoformat(), key)).lastrowid
        publish_candidate(lab, db, job, request, result)
        return job


def enroll_archived(lab, jobs):
    """Enroll only explicitly named, completed candidates, using their original frozen input."""
    image = image_id()
    enrolled = {}
    with lab.db() as db:
        lab.jobs.schema(db)
        db.execute("BEGIN IMMEDIATE")
        for job in dict.fromkeys(jobs):
            record = db.execute("""SELECT j.request,j.auto_key,w.result FROM paper_job j
                JOIN paper_walk_result w ON w.job=j.id WHERE j.id=? AND j.state='DONE'
                AND j.auto_key LIKE 'daily-candidate:%'""", (job,)).fetchone()
            if not record:
                raise ValueError(f"#{job} 不是已完成的日频候选研究")
            request, result = json.loads(record["request"]), json.loads(record["result"])
            program = DynamicProgram.model_validate(request["programs"][0])
            source = request["researchSource"]["id"]
            terms = request["funding"]
            row = result["studies"][program.family]
            if (source not in (*SOURCES, "buffer") or request != research_request(program, source, result["asOf"], terms)
                    or candidate_key(request) != record["auto_key"] or result["image"] != image
                    or terms["amount"] != CAPITAL or result.get("funding") != {program.family: terms}
                    or row["funding"] != terms or not row["portfolioAware"] or row["selection"]["mode"] != "MARKET_DAILY"
                    or row["selection"]["rule"] != program.screen.model_dump(mode="json")
                    or any(row.get(k) != v for k, v in request["programs"][0].items() if k != "code")):
                raise ValueError(f"#{job} 冻结策略、研究环境或本金不匹配")
            if not cross_enrollment.assess(row)[0]:
                raise ValueError(f"#{job} 不满足成对模拟条件")
            publish_candidate(lab, db, job, request, result)
            enrolled[job] = (row["paperTier"], row["versions"])
    return enrolled


def main():
    parser = ArgumentParser(description="万元整手日频候选策略，默认仅回放")
    parser.add_argument("candidate", nargs="?", choices=(*SOURCES, "buffer"))
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--parent", type=int)
    parser.add_argument("--date", type=date.fromisoformat)
    parser.add_argument("--register", action="store_true", help="归档并为通过的策略新开独立模拟对照")
    parser.add_argument("--enroll-job", type=int, nargs="+", help="按完成研究编号成对加入前向模拟，不重跑历史")
    args = parser.parse_args()
    lab = PaperLab(args.data_dir / "paper-trading.db", None,
                   index_store=SnapshotStore(args.data_dir / "market-data-snapshots.db"))
    if args.enroll_job:
        if args.candidate or args.parent is not None or args.register or args.date:
            parser.error("--enroll-job 仅配合 --data-dir 使用")
        for job, (tier, legs) in enroll_archived(lab, args.enroll_job).items():
            print("研究编号", job, tier, legs)
        return
    if not args.candidate:
        parser.error("请选择候选策略或提供 --enroll-job")
    clock = datetime.now(SHANGHAI)
    available = previous_session(clock.date() + timedelta(days=int(clock.hour >= 17)))
    if not available or args.date and args.date > available:
        raise ValueError("只能研究已完成的收盘日")
    request, result = evaluate(lab, args.candidate, args.parent, str(args.date or available))
    study = next(iter(result["studies"].values()))
    print(study["name"], study["review"], flush=True)
    for key in ("development", "holdout"):
        sample = study["dailyExecution"][key]
        print(key, sample["start"], sample["end"], sample["benchmark"], sample["strategy"], sample["control"], flush=True)
    if args.register:
        print("研究编号", register(lab, request, result))


if __name__ == "__main__":
    main()
