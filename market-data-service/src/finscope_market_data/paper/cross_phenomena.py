"""Bounded, dated observations for new full-market strategies. No trades or network reads."""

import json
import logging
from datetime import date, datetime
from itertools import pairwise
from statistics import fmean, median

from ..forecast.trading_calendar import next_session, previous_session
from . import cross_environment, cross_flows, cross_research_feedback
from .cross_enrollment import finite
from .cross_experiment_archive import digest
from .engine import SHANGHAI, money

LOG = logging.getLogger(__name__)
SECTORS = "observed-sectors"
BREADTH = "observed-breadth"
FLOWS = "observed-flows"
MISSED = "observed-missed"
MIN_WINDOWS = 10
MIN_GROUP = 5
MAX_SESSIONS = 180
INPUT_ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError, ArithmeticError)


def prior_methods(before):
    """Use the end of the publication year as a conservative cutoff. No local performance claims."""
    methods = (
        (11683, 2005, "信息优势", "披露后的低关注漂移", ["filing_age", "earnings_yoy", "amount_ratio_20"],
         "盈利改善披露后，成交额反应较弱的股票是否有延迟定价？", "只移除成交额确认条件", "低关注也可能意味着流动性不足"),
        (15940, 2010, "风险溢价", "盈利质量与估值", ["roe", "pb"],
         "同估值区间内，已披露的净资产收益率能否识别便宜但经营恶化的公司？", "价值排序不加盈利质量", "高杠杆可能抬高净资产收益率"),
        (17653, 2011, "资金行为", "短期抛压和流动性补偿", ["return_1", "amount_ratio_20", "volatility_20"],
         "异常成交伴随的短期下跌在不同波动状态下是否有不同的反转幅度？", "只取消波动状态限制", "基本面冲击可能持续"),
        (30917, 2023, "行为偏差", "反转速度与成交活跃度", ["amount_ratio_20", "momentum_5"],
         "短期落后者的反转持续时间是否随成交活跃度变化？", "持有期限固定", "成交额变化难以完全代理换手率"),
    )
    for number, year, mechanism, title, inputs, idea, contrast, risk in methods:
        if f"{year}-12-31" < before:
            card = dict(id=f"nber-{number}", kind="研究文献", mechanism=mechanism, title=title,
                        url=f"https://www.nber.org/papers/w{number}", start=f"{year}-01-01", end=f"{year}-12-31",
                        inputs=inputs, idea=idea, contrast=contrast, counterexample=risk,
                        detail=f"NBER 工作论文 {number}（{year} 年）。采用本地可用字段设计独立检验，A 股效果未知。")
            yield {**card, "fingerprint": digest(card)}


def observation(key, title, mechanism, idea, contrast, risk, fields, first, last, sample, summary, *, job=None):
    return {
        "id": key,
        "kind": "本地发现",
        "title": title,
        "mechanism": mechanism,
        "idea": idea,
        "contrast": contrast,
        "counterexample": risk,
        "inputs": fields,
        "start": first,
        "end": last,
        "count": len(sample),
        "detail": summary,
        "job": job,
        "fingerprint": digest([key, job, first, last, sample]),
    }


def sessions_before(before, limit):
    day = date.fromisoformat(before)
    days = []
    for _ in range(limit):
        day = previous_session(day)
        if not day:
            break
        days.append(str(day))
    return days[::-1]


def industry_gap(left, right):
    """Freeze membership and the boundary before looking at any later sector value."""
    if not left or not right or len(left) < cross_environment.MIN_SECTORS or not left.keys() <= right.keys():
        return None
    ordered = sorted(left, key=lambda name: left[name]["move"], reverse=True)
    k = len(ordered) // 5
    if left[ordered[k - 1]]["move"] == left[ordered[k]]["move"]:
        return None
    moves = [right[name]["move"] for name in ordered]
    return {
        "rising": median(item["move"] for item in left.values()) > 0,
        "leaders": k,
        "others": len(ordered) - k,
        "gap": fmean(moves[:k]) - fmean(moves[k:]),
    }


def market(root, cutoff, before):
    # Five successive sessions after a signal form one label. Never bridge a missing endpoint.
    days = sessions_before(before, MAX_SESSIONS + 1)
    closes, market_rows, rows = {}, [], []
    steps = days[::-5][::-1]
    for day in steps:
        row = cross_environment.load(root, day, cutoff)
        if row and row["covered"] >= max(100, row["universe"] / 2):
            closes[day] = row
    for first, last in pairwise(steps):
        if first not in closes or last not in closes:
            continue
        left, right = closes[first], closes[last]
        if finite(left["breadth"]) and 0 <= left["breadth"] <= 1:
            market_rows.append(
                {
                    "signal": first,
                    "end": last,
                    "breadth": left["breadth"],
                    "move": right["close"] / left["close"] - 1,
                }
            )
        gap = industry_gap(left["sectors"], right["sectors"])
        if gap:
            rows.append({"signal": first, "end": last, **gap})
    high = [r["move"] for r in market_rows if r["breadth"] > 0.5]
    low = [r["move"] for r in market_rows if r["breadth"] <= 0.5]
    if min(len(high), len(low)) >= MIN_GROUP:
        yield observation(
            BREADTH,
            "市场广度和后续指数表现",
            "风险溢价",
            "当近二十日上涨股占比低于一半，减小新仓预算能否减少回撤并改善扣费净额？",
            "使用相同入场排序、持有和退出，对照保持固定新仓预算。初筛后用可比行估计广度，说明覆盖差异。",
            "超跌普遍反弹时，缩减预算可能错过修复。历史广度来自事后整理的全市场截面。",
            ["relative_momentum_20"],
            market_rows[0]["signal"],
            market_rows[-1]["end"],
            market_rows,
            f"近二十日上涨股占比超过一半 {len(high)} 窗，其余 {len(low)} 窗，随后五日沪深 300 平均涨幅分别为"
            f" {fmean(high):+.2%}、{fmean(low):+.2%}，中位数 {median(high):+.2%}、{median(low):+.2%}。"
            "每五个交易日观察一次，收盘到收盘，未扣费。",
        )
    up = [r["gap"] for r in rows if r["rising"]]
    down = [r["gap"] for r in rows if not r["rising"]]
    if min(len(up), len(down)) < MIN_GROUP:
        return
    yield observation(
        SECTORS,
        "行业强势的延续与市场广度",
        "行为偏差",
        "行业普涨时，领先行业下一周的优势能否持续？用当日同行五日涨幅中位数识别行业强弱。",
        "相同股票池、选股和退出，仅移除行业广度条件。初筛后广度是全市场广度的近似。",
        "反弹时落后行业可能补涨，集中配置前期赢家会扩大回撤。",
        ["industry", "momentum_5"],
        rows[0]["signal"],
        rows[-1]["end"],
        rows,
        f"每五个交易日取一次，行业中位涨幅前 20% 相对其余行业的随后五日平均差。"
        f"行业涨幅中位数为正 {len(up)} 窗 {fmean(up):+.2%}，其余 {len(down)} 窗 {fmean(down):+.2%}。"
        "按行业等权，成分可变，收盘到收盘，未扣费。跨界并列或后续行业缺测则整窗剔除。",
    )


def flows(root, record):
    job, created, end, sample, sessions = record
    days = [point[0] for point in sample["curve"]]
    if (
        not days
        or days != sorted(set(days))
        or days[0] != sample["start"]
        or days[-1] != sample["end"]
        or len(days) != sample["days"]
    ) or any(str(next_session(date.fromisoformat(a))) != b for a, b in pairwise(days)):
        return None
    frames, pairs = {}, {}
    for i in range(3, len(days) - 2, 4):
        d = days[i]
        selected = sessions[d]
        if (
            selected["candidates"] == selected["ready"]
            and len(set(selected["ready"])) == len(selected["ready"]) == 120
        ):
            pairs[d] = days[i + 2]
            for key in (d, days[i + 2]):
                frames[key] = {code: {} for code in selected["ready"]}
    coverage = cross_flows.attach_prior(root, frames, days, end, recorded_before=created)
    rows = []
    for d, later in pairs.items():
        info = coverage[d]
        if (
            info != sessions[d].get("flowCoverage")
            or not cross_flows.usable(info)
            or not cross_flows.usable(coverage[later])
        ):
            continue
        groups = {True: [], False: []}
        for code, item in frames[d].items():
            values = item["prior_flows"]
            after = frames[later][code]["prior_flows"]
            if values and values[1] != 0 and values[2] > 0:
                groups[values[1] > 0].append(after[2] > 0 if after else None)
        same, flip = groups[True], groups[False]
        if min(len(same), len(flip)) >= MIN_GROUP and None not in same + flip:
            rows.append(
                {
                    "day": d,
                    "dates": info["dates"],
                    "end": coverage[later]["dates"][-1],
                    "same": [sum(same), len(same)],
                    "flip": [sum(flip), len(flip)],
                }
            )
    if len(rows) < MIN_WINDOWS:
        return None
    rates = [fmean(r[k][0] / r[k][1] for r in rows) for k in ("same", "flip")]
    return observation(
        FLOWS,
        "连续净流入与负转正",
        "资金行为",
        "同样最近一天净流入，连续流入与刚从净流出转正的股票，哪一类在后续交易中更有优势？",
        "固定日均成交额初筛前 120 只、相同持有与退出，用前三个交易日的流入次序区分两组。",
        "持续流入可能意味着拥挤，资金方向的延续不等于价格上涨。",
        ["prior_flows"],
        rows[0]["dates"][0],
        rows[-1]["end"],
        rows,
        f"事后重建资金流，按原初筛每四个交易日取一次，共 {len(rows)} 窗。信号日前两天连续流入与负转正后，"
        f"信号次日净流入的比例分别为 {rates[0]:.1%}、{rates[1]:.1%}，逐窗等权。只用原信号日名单，后续流量缺测则整窗剔除。",
        job=job,
    )


def missed(record):
    job, _, _, sample, _ = record
    if not cross_research_feedback.opportunities(sample):
        return None
    main, peer = [
        {o["code"] for o in sample[key] if o["action"] == "成交" and o["side"] == "BUY"}
        for key in ("orders", "controlOrders")
    ]
    codes = peer - main
    items = [(s["code"], -s["onlyControl"]) for s in sample["contributions"]["stocks"] if s["code"] in codes]
    if len(items) != len(codes) or len(items) < MIN_WINDOWS or not all(finite(v) for _, v in items):
        return None
    values = [v for _, v in items]
    total = money(sum(values))
    largest = max(values, key=abs)
    return observation(
        MISSED,
        "独有成交与收益集中度",
        "风险溢价",
        "如果收益集中在少数成交，跨行业分散入场能否缓解对个股的依赖？独立设计入场依据与退出机制。",
        "相同入场评分和总仓位预算，对照取消行业分散约束。比较扣费净额，并检查个股贡献集中度。",
        "行业趋势集中时，分散可能持续错过领涨股。只有对照买过的证券不一定是可追回的收益。",
        ["industry"],
        sample["start"],
        sample["end"],
        items,
        f"原开发段仅对照买入 {len(items)} 只，其中盈利 {sum(v > 0 for v in values)} 只，亏损 {sum(v < 0 for v in values)} 只。"
        f"扣费贡献合计 {total:+.2f} 元，剔除绝对贡献最大的一只后 {money(total - largest):+.2f} 元。"
        f"本金 {sample['capital']:,.0f} 元，含期末持仓。",
        job=job,
    )


def prior_books(db, cutoff, before):
    # Read only the development account. No order, metric or shortlist from the holdout reaches a detector.
    records = db.execute(
        """
        SELECT j.id, j.created, j.request->>'$.researchDate', j.request->>'$.capital',
               coalesce(s.value->'$.dailyExecution.development',s.value->'$.execution.development'),
               s.value->>'$.validation.mechanism', s.value->'$.dailyExecution.unavailableDates'
        FROM paper_job j JOIN paper_walk_result w ON w.job=j.id, json_each(w.result,'$.studies') s
        WHERE j.state='DONE' AND j.created<? AND j.request->>'$.researchDate'<?
          AND j.auto_key GLOB 'daily-candidate:*' AND j.request->>'$.direction.pool'='MARKET_DAILY'
          AND j.request->>'$.portfolioAware'=1 AND json_type(j.request,'$.personalStudy') IS NULL
          AND json_type(j.request,'$.dynamicParent') IS NULL AND json_type(s.value,'$.revisionOf') IS NULL
        ORDER BY j.id DESC LIMIT 24
    """,
        (cutoff.isoformat(), cutoff.date().isoformat()),
    )
    for job, created, end, capital, raw, mechanism, gaps in records:
        try:
            sample = json.loads(raw or "{}")
            stamp = datetime.fromisoformat(created)
            if not stamp.tzinfo or stamp >= cutoff or not cross_research_feedback.complete(sample):
                continue
            if (
                not sample["start"] < sample["end"] < before
                or sample["end"] > end
                or sample.get("capital") != capital
            ):
                continue
            if (
                not finite(capital)
                or capital <= 0
                or any(sample["start"] <= d <= sample["end"] for d in json.loads(gaps or "{}"))
            ):
                continue
        except INPUT_ERRORS as error:
            LOG.warning("Skip invalid development account #%s: %s", job, type(error).__name__)
            continue
        sessions = {}
        if mechanism == "inflow":
            sessions = {
                d: json.loads(s)
                for d, s in db.execute(
                    """
                SELECT f.key, f.value FROM paper_walk_result w, json_each(w.result,'$.studies') study,
                json_each(study.value,'$.selection.sessions') f
                WHERE w.job=? AND f.key BETWEEN ? AND ?
            """,
                    (job, sample["start"], sample["end"]),
                )
            }
        yield job, stamp, end, sample, sessions


def discover(db, root, cutoff, before):
    if cutoff.tzinfo is None or before >= cutoff.astimezone(SHANGHAI).date().isoformat():
        return []
    cards = {}
    try:
        for item in market(root, cutoff, before):
            cards[item["id"]] = item
    except INPUT_ERRORS as error:
        LOG.warning("Skip market observation: %s", type(error).__name__)
    for record in prior_books(db, cutoff.astimezone(SHANGHAI), before):
        for key, detector in ((FLOWS, flows), (MISSED, missed)):
            if key in cards or (key == FLOWS and not record[-1]):
                continue
            try:
                item = detector(root, record) if key == FLOWS else detector(record)
            except INPUT_ERRORS as error:
                LOG.warning("Skip %s observation #%s: %s", key, record[0], type(error).__name__)
                continue
            if item:
                cards[key] = item
    return list(cards.values())
