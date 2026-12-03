"""Bounded daily Codex strategy authoring. No generated Python or live broker access."""

import asyncio
from datetime import datetime, timedelta
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from os import replace
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field
from .alpha_trials import Panel, baseline, gate, read, lot, replay, CAPITALS, SPLIT, END
from .research import QUANT_EFFORT, RESEARCH_MODEL, invoke

ZONE = ZoneInfo("Asia/Shanghai")


class Proposal(BaseModel):
    source: Literal["信息优势", "行为偏差", "资金行为", "风险溢价"]
    prediction: str = Field(min_length=8, max_length=500)
    falsifier: str = Field(min_length=8, max_length=500)
    comparison: str = Field(min_length=8, max_length=500)
    title: str = Field(min_length=2, max_length=80)
    rationale: str = Field(min_length=10, max_length=1500)
    formula: str = Field(min_length=1, max_length=500)
    days: Literal[5, 10, 15, 20]
    stop: Literal[4, 6, 8, 10]


def accounts(root):
    out = []
    with read(root, "paper-trading.db") as db:
        db.execute("BEGIN")
        for num, raw, cap in db.execute("""SELECT id,book,json_extract(spec,'$.capital') FROM paper_account
                                          JOIN paper_version USING(id) WHERE id IN (1,2)"""):
            book = json.loads(raw)
            last = db.execute(
                "select point from paper_point where id=? order by at desc limit 1", (num,)
            ).fetchone()
            if not last or not cap:
                continue
            p = json.loads(last[0])
            traded = {
                c
                for (c,) in db.execute(
                    """select distinct json_extract(e.value,'$.code') from paper_point p,
               json_each(p.point,'$.events') e where p.id=? and json_extract(e.value,'$.action')='成交'""",
                    (num,),
                )
            }
            rejected = {}
            for code, reason, n in db.execute(
                """SELECT json_extract(e.value,'$.code'),json_extract(e.value,'$.reason'),count(*)
                 FROM paper_point p,json_each(p.point,'$.events') e WHERE p.id=? AND json_extract(e.value,'$.action')='未成交'
                 AND json_extract(e.value,'$.side')='BUY' GROUP BY 1,2""",
                (num,),
            ):
                rejected.setdefault(code, []).append(f"{reason} ×{n}")
            stocks = [
                dict(
                    code=c,
                    net=book["marks"][c] / a - 1,
                    min=round(a * lot(c) + 5, 2),
                    held=c in traded,
                    rejected=rejected.get(c, []),
                )
                for c, a in book["anchors"].items()
                if a and c in book["marks"]
            ]
            out.append(
                dict(
                    id=num,
                    at=p["at"],
                    capital=cap,
                    net=p["equity"] / cap - 1,
                    pool=p["benchmark"] / cap - 1,
                    fees=book["fees"],
                    fills=book["fills"],
                    stocks=sorted(stocks, key=lambda r: -r["net"]),
                )
            )
    return out


def save(path, value):
    content = json.dumps(value, ensure_ascii=False, allow_nan=False)
    with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as tmp:
        tmp.write(content)
    replace(tmp.name, path)


def get(path, otherwise=None):
    return json.loads(path.read_bytes()) if path.exists() else otherwise


def propose(root, today):
    archive = root / "alpha-daily"
    archive.mkdir(exist_ok=True)
    file = archive / (today + ".json")
    if file.exists():
        return get(file)
    history = [get(p) for p in sorted(archive.glob("*.json"))[-20:]]
    previous = [
        dict(
            **r["spec"],
            development=[
                {k: a[k] for k in ("capital", "net", "dd", "fills")}
                for a in r["results"].get("开发", [])
                if a["key"] == "ai"
            ],
        )
        for r in history
    ]
    dev = get(root / "alpha-baseline.json")["results"]["开发"]
    summary = [{k: r[k] for k in ("label", "capital", "net", "dd", "excess", "fees", "fills")} for r in dev]
    prompt = """提出一个有经济逻辑、低换手、与已有不同的 A 股日频策略，中文标题、假设、失效风险。
只用昨日收盘信息选股，次日开盘成交；每个行业最多1只，最多3只，每只1/3权益，满 days 天或收盘跌破 stop% 后次日开盘退出。两档本金1万、10万，最低佣金5元。
formula 是单行 Python 数值表达式，正分降序入场，其余放弃。只允许 + - * / abs min max、比较、and or、x if condition else 0；不支持指数、赋值或其他调用。
变量仅限 r1 r5 r20(个股1、5、20日收益)，industry(行业5日均值)，breadth(行业5日上涨比例)，market(沪深300近5日)，vol(昨日成交额/前20日均额)，risk(20日每日收益标准差)，location(20日价格区间内收盘位置)。收益和风险为小数，1%=0.01。避免追极端波动和稀疏条件，不要承诺收益。
开发期回测、模拟账户交易费用、最近方案如下。"""
    from .alpha_feedback import account_feedback

    costs = account_feedback(root, accounts(root))
    prompt += """补充可用的历史字段：pe 为当日 PE TTM 倍数；roe、profit、revenue 是已披露 ROE、利润同比和收入同比（小数）；sector20、market20、excess1 为行业和指数 20 日收益、个股减行业 1 日收益。orderEvent、approvalEvent 表示近三个交易日有本公司已确认订单或批准，adverseEvent 表示最近五个交易日有已知重大利空，newsCovered 表示新闻近三日每天至少有两家来源。缺实际输入的股票不会入选。提案请选择信息优势、行为偏差、资金行为或风险溢价之一；轮换与近期不同的机制，写出收益来源、可证伪预测、失效条件及单变量对照。优先解释真实成本、错过的领涨股和模型仓位决策。账户反馈是发现问题的当下材料，不属于历史选股因子。不得把过去检验段用于反复挑参数。"""
    batch = get(root / "alpha-mechanisms.json", {})
    tested = [
        {k: r[k] for k in ("key", "capital", "net", "excess", "fees", "fills", "issues")}
        for r in batch.get("results", {}).get("开发", [])
    ]
    pair = get(root / "a03-research-pair.json", {})
    context = dict(
        development=summary,
        mechanismDevelopment=tested,
        methods=batch.get("methods", {}),
        accountFeedback=costs,
        a03Pair=(pair.get("curve") or [])[-1:],
        previous=previous,
    )
    spec = invoke(Proposal, prompt + json.dumps(context, ensure_ascii=False)).model_dump()
    if any(s["formula"].replace(" ", "") == spec["formula"].replace(" ", "") for s in previous):
        raise ValueError("模型重复提出相同选股公式")
    from .alpha_formula import compile_score

    compile_score(spec["formula"])
    record = dict(
        date=today, spec=spec, model=RESEARCH_MODEL, reasoningEffort=QUANT_EFFORT,
        results={}, gates={}, accountFeedback=costs,
    )
    save(file, record)
    return record


def trial(panel, record, root):
    from .alpha_tape import RawTape
    from .alpha_replay import historical
    from .alpha_trials import candidates

    days = list(panel.groups)
    count = 28
    if len(days) < count * 2 or min(panel.cover[d][0] for d in days[-56:]) < 30:
        raise ValueError("缺少足量历史行业和价格")
    split = SPLIT if days[-1] == END else days[-count]
    for label, window in (
        ("开发", [d for d in days[-120:] if d < split]),
        ("检验", [d for d in days if d >= split]),
    ):
        first = panel.days[panel.days.index(days[-min(len(days), 120)]) - 1]
        tape = RawTape(root, first, days[-1])
        outcomes = []
        for key in ("ai", "hold"):
            ranks = {
                d: [(c, s, n) for c, s, _, n in candidates(panel, d, key, record["spec"])] for d in window
            }
            for cap in CAPITALS:
                row = historical(
                    panel,
                    tape,
                    window,
                    ranks,
                    key,
                    cap,
                    record["spec"]["days"],
                    record["spec"]["stop"] / 100,
                    halt_at=0.10,
                )
                row["label"] = record["spec"]["title"] if key == "ai" else "被动等额持有"
                outcomes.append(row)
        record["results"][label] = outcomes
    record["executionMethod"] = "RAW_FIRST_5M"
    issues = gate(record["results"]["检验"], "ai")
    if any(r["issues"] for rows in record["results"].values() for r in rows):
        issues.append("行情缺口或公司行动待核对")
    record["gates"]["ai"] = issues


def advance_archive(root, panel):
    for path in sorted((root / "alpha-daily").glob("*.json")):
        record = get(path)
        if not record.get("enabled"):
            continue
        prior = record["results"].get("前向模拟", [])
        cutoff = prior[0]["curve"][-1]["day"] if prior else record["enabled"]
        days = [d for d in panel.groups if d > cutoff]
        if not days:
            continue
        if min(panel.cover[d][0] for d in days) < 30:
            raise ValueError("前向行情不足")
        plan = record.get("plan", {})
        settlements = {plan["day"]: plan["settlement"]} if plan.get("matched") else {}
        record.setdefault("missed", []).extend(d for d in days if d not in settlements)
        from .alpha_tape import RawTape

        marks = RawTape(root, days[0], days[-1]) if record.get("executionMethod") == "RAW_FIRST_5M" else None
        record["results"]["前向模拟"] = [
            replay(
                panel,
                days,
                k,
                10000,
                record["spec"] if k == "ai" else None,
                prior[i] if prior else None,
                settlements=settlements,
                raw_tape=marks,
            )
            for i, k in enumerate(("ai", "hold"))
        ]
        latest = get(path)
        if latest.get("plan", {}).get("stamp") == plan.get("stamp") and latest.get("plan", {}).get("matched"):
            record["plan"] = latest["plan"]
        save(path, record)


def run(root, today, end, *, new_formula=True):
    panel = Panel(root, end)
    if not panel.days or panel.days[-1] != end:
        raise ValueError("沪深 300 收盘记录未更新")
    if not (root / "alpha-baseline.json").exists():
        save(root / "alpha-baseline.json", baseline(panel))
    advance_archive(root, panel)
    from .alpha_open import plan_next

    active = {path: r for path in (root / "alpha-daily").glob("*.json") if (r := get(path)).get("enabled")}
    if active:
        previous_plans = {path: r.get("plan", {}).get("stamp") for path, r in active.items()}
        plan_next(root, panel, list(active.values()))
        for path, r in active.items():
            plan = r.get("plan", {})
            if (
                plan.get("stamp") != previous_plans[path]
                and datetime.now(ZONE).isoformat() < plan["day"] + "T09:30"
            ):
                save(path, r)
        if panel.days[-1] > end:
            del panel.groups[panel.days.pop()]
    if not new_formula:
        save(root / "alpha-status.json", dict(date=today, end=end, state="已完成"))
        return
    record = propose(root, today)
    from .alpha_registry import daily_version, write_versions

    write_versions(root, [daily_version(record)])
    if not record["results"]:
        trial(panel, record, root)
        if not record["gates"]["ai"]:
            if sum(bool(get(p).get("enabled")) for p in (root / "alpha-daily").glob("*.json")) < 2:
                record["enabled"] = datetime.now(ZONE).date().isoformat()
            else:
                record["gates"]["ai"].append("前向模拟已满 2 个名额")
        save(root / "alpha-daily" / (today + ".json"), record)
    save(root / "alpha-status.json", dict(date=today, end=end, state="已完成"))


def snapshot(root, date=None):
    from .alpha_feedback import account_feedback

    current_accounts = accounts(root)
    paths = sorted((root / "alpha-daily").glob("*.json"), reverse=True)
    return dict(
        status=get(root / "alpha-status.json", {}),
        baseline=get(root / "alpha-baseline.json"),
        revised=get(root / "alpha-revised.json"),
        quality=get(root / "alpha-quality.json"),
        pair=get(root / "a03-research-pair.json"),
        mechanisms=get(root / "alpha-mechanisms.json"),
        dates=[p.stem for p in paths],
        active=[p.stem for p in paths if get(p).get("enabled")],
        daily=next((get(p) for p in paths if date is None or p.stem == date), None),
        accounts=current_accounts,
        feedback=account_feedback(root, current_accounts),
    )


async def maintain(root, router, stop, paper):
    await asyncio.gather(_daily_worker(Path(root), router, stop, paper), _opening_worker(Path(root), paper, stop))


async def _opening_worker(root, paper, stop):
    from .alpha_open import opening_tick
    import logging

    while not stop.is_set():
        now = datetime.now(ZONE)
        if now.hour == 9 and 35 <= now.minute < 40:
            try:
                await opening_tick(root, paper, now)
            except Exception as exc:
                logging.getLogger(__name__).warning("Alpha opening unavailable: %s", type(exc).__name__)
        try:
            await asyncio.wait_for(stop.wait(), 10 if now.hour == 9 else 120)
        except asyncio.TimeoutError:
            pass


async def _daily_worker(root, router, stop, paper):
    from ..forecast.trading_calendar import previous_session
    from ..models import StockSymbol, DataCapability
    import logging

    root = Path(root)
    while not stop.is_set():
        now = datetime.now(ZONE)
        day = now.date().isoformat()
        delay = 20 if now.hour == 9 else 180
        if now.hour == 9 and 20 <= now.minute < 41:
            try:
                await asyncio.wait_for(stop.wait(), 20)
            except asyncio.TimeoutError:
                pass
            continue
        try:
            from . import daily_python
            await asyncio.to_thread(daily_python.queue, paper.jobs, now)
            status = get(root / "alpha-status.json", {})
            if now.hour >= 8 and day > END and (root / "quant/industry-membership-history.json").exists():
                cutoff = previous_session(now.date() + timedelta(days=int(now.hour >= 21)))
                if cutoff is None:
                    raise ValueError("交易日历未覆盖当前日期")
                end = str(cutoff)
                if (status.get("date"), status.get("end"), status.get("state")) != (day, end, "已完成"):
                    save(root / "alpha-status.json", dict(date=day, end=end, state="计算中"))
                    await router.fetch(
                        DataCapability.DAILY_BARS,
                        StockSymbol(market="SH", code="000300"),
                        limit=850,
                        require_adjusted=True,
                        force_refresh=True,
                    )
                    await asyncio.to_thread(run, root, day, end, new_formula=False)
        except Exception as exc:
            logging.getLogger(__name__).warning("Daily alpha failed: %s", type(exc).__name__)
            detail = str(exc) if type(exc) in (ValueError, RuntimeError) else type(exc).__name__
            save(root / "alpha-status.json", dict(date=day, state="一小时后重试 · " + detail[:120]))
            delay = (
                min(3600, max(30, (9 * 60 + 20 - now.hour * 60 - now.minute) * 60))
                if now.hour < 9 or (now.hour == 9 and now.minute < 20)
                else 3600
            )
        try:
            await asyncio.wait_for(stop.wait(), delay)
        except asyncio.TimeoutError:
            pass
