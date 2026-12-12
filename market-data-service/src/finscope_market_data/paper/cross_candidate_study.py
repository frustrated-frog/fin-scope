"""Replay frozen daily candidates and optionally register an independent paper pair."""
from argparse import ArgumentParser
from datetime import date, datetime, timedelta
import hashlib
import json
from math import isfinite
from pathlib import Path

from ..forecast.trading_calendar import consecutive_observed_sessions, previous_session
from ..snapshot_store import SnapshotStore
from . import cross_candidates, cross_job, cross_managed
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
    execution = study["dailyExecution"]
    if execution.get("unavailableDates"):
        return ["日线开盘行情不完整"]
    reasons = []
    for phase, label in (("development", "开发期"), ("holdout", "留出期")):
        sample = execution[phase]
        main, control = sample["strategy"], sample["control"]
        if any(not leg["fills"] or leg["net"] is None or not isfinite(leg["net"])
               or leg["staleMarks"] or leg["unresolvedActionDays"] or leg["missingRaw"]
               for leg in (main, control)):
            reasons.append(label + "缺少成交或估值、权益不完整")
            continue
        if not study[phase]["distinctDecisions"]:
            reasons.append(label + "无有效决策差异")
        if main["net"] <= 0 or main["net"] <= control["net"]:
            reasons.append(label + "未取得正收益并领先对照")
        if phase == "holdout" and main["net"] <= sample["benchmark"]:
            reasons.append("留出期未跑赢沪深300")
        if study.get("revisionOf") and main["maximumDrawdown"] > control["maximumDrawdown"]:
            reasons.append(label + "较原版回撤扩大")
    return reasons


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


def register(lab, request, result):
    """A complete study, both versions and both new books become visible in one transaction."""
    program = DynamicProgram.model_validate(request["programs"][0])
    study = result["studies"][program.family]
    if result["asOf"] != request["researchDate"] or study["holdout"]["end"] != result["asOf"]:
        raise ValueError("归档日期不一致")
    issues = concerns(study)
    if study["dailyExecution"].get("unavailableDates"):
        raise ValueError("日线行情不全，请补齐后重跑")
    digest = hashlib.sha256(cross_job.encoded(request).encode()).hexdigest()
    key = "daily-candidate:" + digest
    with lab.db() as db:
        lab.jobs.schema(db)
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute("SELECT id FROM paper_job WHERE auto_key=?", (key,)).fetchone()
        if previous:
            return previous["id"]
        note = "仅历史回测" if issues else "已开立主策略和对照两个独立模拟账户"
        job = db.execute("INSERT INTO paper_job(state,request,created,auto_key,log) VALUES('DONE',?,?,?,?)",
                         (cross_job.encoded(request), datetime.now(SHANGHAI).isoformat(), key,
                          cross_job.encoded([note]))).lastrowid
        if not issues:
            study["versions"] = cross_job.publish(lab.jobs, db, job, program, result["image"], study, Program,
                                                  paired=True, origin=request["origin"])
        cross_job.save(db, job, result)
        return job


def main():
    parser = ArgumentParser(description="万元整手日频候选策略，默认仅回放")
    parser.add_argument("candidate", choices=(*SOURCES, "buffer"))
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--parent", type=int)
    parser.add_argument("--date", type=date.fromisoformat)
    parser.add_argument("--register", action="store_true", help="归档并为通过的策略新开独立模拟对照")
    args = parser.parse_args()
    clock = datetime.now(SHANGHAI)
    available = previous_session(clock.date() + timedelta(days=int(clock.hour >= 17)))
    if not available or args.date and args.date > available:
        raise ValueError("只能研究已完成的收盘日")
    lab = PaperLab(args.data_dir / "paper-trading.db", None,
                   index_store=SnapshotStore(args.data_dir / "market-data-snapshots.db"))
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
