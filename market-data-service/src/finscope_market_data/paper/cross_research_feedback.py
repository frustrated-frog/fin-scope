"""Bounded observations for the next full-market strategy. Never pass the previous review to its author."""

import json

from . import cross_forward_review
from .cross_enrollment import finite
from .engine import money

GUIDE = """
observations 为按来源和日期核对的研究线索。区分开发段回放、共同结算的模拟和以往规则检查。
对照独有的证券同时统计正负表现，不能把对照利润当作可额外获得的收益。税费已计入净额。
先排除错过窗口、缺行情、条件无输入及两组同成交。不能把执行故障解释为选股失败。
diagnosis 只标记开发段中日均贡献及每单位资金相对表现同时下降的一项。buy 为买入至收盘，carry 为续持，sell 为卖出前隔夜。
perUnit 为相同时段相对指数的毛收益率，mean 为日均贡献，均为小数。阶段走弱可以与组合总体改善并存，不代表因果关系。
环境复盘按前收盘指数近 20 日涨跌幅（±2% 内震荡）和个股上涨占比划分趋势，另对比相隔五日的前五行业。
环境组至少各有 10 日，可能只覆盖部分日期。分组并非独立试验，不能把补建标签当作当时已知的交易信号。
结合一条线索提出一个能在现有输入下区分两组的改动，说明在哪种情况下反而会变差。
previousTest 只含上次预先约定的指标与开发段结果，gap 为主策略减对照。NET 为扣费净额差，FEES 为税费差，
DRAWDOWN 为回撤幅度差（百分点），netGap 始终为扣费净额差（元）。met 仅指这一项是否改善。
pairedExperiments 仅含冻结后首 20 个共同收益日的独立配对模拟。金额单位元，差值为子版减原版，drawdownGap 为回撤幅度之差（小数）。
同时分析负面结果，不要把短窗相对改善写成盈利、因果证据或年化预期。每组只计一次，后续修改必须另建版本。
"""
SIDES = ("strategy", "control")


def complete(sample):
    return (
        all(sample.get(k) for k in ("start", "end", "days"))
        and not any(
            sample.get(k) for k in ("openingGaps", "unresolved", "actionErrors")
        )
        and all(
            finite(leg.get("net"))
            and finite(leg.get("fees"))
            and leg["fees"] >= 0
            and type(leg.get("fills")) is int
            and leg["fills"] >= 0
            and all(
                leg.get(k) == 0
                for k in ("staleMarks", "unresolvedActionDays", "missingRaw")
            )
            for leg in (sample.get(side, {}) for side in SIDES)
        )
    )


def observation(job, source, sample, text):
    return {
        "job": job,
        "source": source,
        "start": sample["start"],
        "end": sample["end"],
        "detail": text,
    }


def pair(job, source, sample, capital=None):
    main, peer = (sample[side] for side in SIDES)
    if capital is None:
        left, right = main["pnl"], peer["pnl"]
    else:
        left, right = (money(capital * leg["net"]) for leg in (main, peer))
    return observation(
        job,
        source,
        sample,
        (
            f"{sample['days']} 个交易日，主策略 / 对照成交 {main['fills']} / {peer['fills']} 笔，"
            f"税费 {main['fees']:.2f} / {peer['fees']:.2f} 元，扣费盈亏 {left:+.2f} / {right:+.2f} 元，"
            f"相差 {money(left - right):+.2f} 元。"
        ),
    )


def opportunities(sample):
    """Each development book starts in cash. Require an actual buy and no main fill in the entire window."""
    contributions = sample.get("contributions", {})
    if (
        not finite(contributions.get("residual"))
        or abs(contributions["residual"]) > 0.01
    ):
        return None
    held = []
    for side, key in zip(SIDES, ("orders", "controlOrders"), strict=True):
        fills = [e for e in sample.get(key, []) if e["action"] == "成交"]
        if len(fills) != sample[side]["fills"]:
            return None
        held.append({e["code"] for e in fills if e["side"] == "BUY"})
    exclusive = held[1] - held[0]
    if not exclusive:
        return None
    values = {
        r["code"]: -r["onlyControl"]
        for r in contributions.get("stocks", [])
        if r["code"] in exclusive
        and finite(r.get("onlyControl"))
        and r.get("shared") == r.get("onlyStrategy") == 0
    }
    if values.keys() != exclusive:
        return None
    winners = sorted((n, c) for c, n in values.items() if n > 0)
    losers = sorted((n, c) for c, n in values.items() if n < 0)
    examples = "、".join(
        f"{code} {net:+.2f} 元" for net, code in winners[-1:] + losers[:1]
    )
    return (
        f"仅对照买入 {len(values)} 只，盈利 {len(winners)} 只、亏损 {len(losers)} 只，"
        f"对照扣费合计 {money(sum(values.values())):+.2f} 元（含期末持仓）。{examples}"
    )


def development(job, sample, capital, cutoff, unavailable=()):
    if (
        not complete(sample)
        or not finite(capital)
        or capital <= 0
        or sample.get("capital") != capital
        or sample["end"] >= str(cutoff.date())
        or any(sample["start"] <= day <= sample["end"] for day in unavailable)
    ):
        return []
    rows = [pair(job, "日线开发段", sample, capital)]
    missed = opportunities(sample)
    if missed:
        rows.append(observation(job, "日线开发段", sample, missed))
    return rows


def desk_observations(job, study, capital, cutoff):
    """Current research inputs. Never present a retrospective observation as a frozen objective."""
    execution = study.get("dailyExecution") or {}
    sample = execution.get("development") or {}
    checks = (study.get("revisionEffect") or {}).get("development", {})
    if checks.get("fillDays") == 0 and sample.get("end") and sample.get("start"):
        return [observation(job, "既往开发段", sample, check_reason(checks))]
    return development(job, sample, capital, cutoff, execution.get("unavailableDates", {}))


def forward(job, review):
    total = review.get("total")
    if not total or review.get("verdict") == cross_forward_review.Verdict.INCOMPLETE:
        return []
    rows = [pair(job, "配对模拟", total)]
    expired = sum(total[side]["expired"] for side in SIDES)
    if expired or not total["fillDays"]:
        rows[0]["detail"] += (
            f"成交差异 {total['fillDays']} 日，双方错过窗口共 {expired} 条，不能据此推断策略增益。"
        )
    return rows


def mechanism(parent, trigger):
    sample = parent["diagnosis"]
    if trigger["kind"] == "FORWARD":
        return forward(parent["job"], sample["forwardReview"])
    rows = [pair(parent["job"], "五分钟开发段", sample, parent["capital"])]
    missed = sample["onlyControl"]
    if missed["count"]:
        rows.append(
            observation(
                parent["job"],
                "五分钟开发段",
                sample,
                (
                    f"对照独有的已清仓交易 {missed['count']} 笔，扣费合计 {missed['net']:+.2f} 元。"
                ),
            )
        )
    return rows


def check_reason(stats):
    if stats.get("checked") == 0 and stats.get("missing"):
        return "没有一次有效判断，不能评价规则效果"
    return stats.get("reason") or "没有观测到成交差异"


def material(entry):
    """Routing can use prior admission results. Neither prompt receives the underlying holdout or verdict text."""
    parent = {
        k: v
        for k, v in entry.items()
        if k not in ("review", "tierReasons", "source", "performance")
    }
    if "performance" in entry:
        parent["performance"] = {
            "development": entry["performance"].get("development", {})
        }
        if (
            entry.get("managed")
            and entry.get("pool") == "MARKET_DAILY"
            and not any(
                row["source"] == "日线开发段" for row in entry.get("observations", [])
            )
        ):
            parent["performance"] = {
                "development": {"reason": "原开发段缺少可核对的成交、行情或权益资料"}
            }
    observations = list(parent.get("observations", []))
    for prior in parent.get("priorDevelopment", []):
        stats = prior.get("development")
        if (
            not stats
            or parent["job"] not in (prior.get("parent"), prior.get("job"))
            or stats.get("fillDays") != 0
        ):
            continue
        detail = (
            f"前次改动「{prior['name']}」有效判断 {stats['checked']} 次，缺数 {stats['missing']} 次，"
            f"触发 {stats['hits']} 次，成交差异 0 日。{check_reason(stats)}"
        )
        record = {
            "job": prior["job"],
            "source": "既往开发段",
            "end": prior["through"],
            "detail": detail,
        }
        if record not in observations:
            observations.insert(0, record)
        break
    parent["observations"] = observations
    return parent


def previous_test(study, cutoff):
    test = study.get("revisionTest")
    if not test or test["assessedAt"] >= cutoff.isoformat():
        return {}
    return {"previousTest": {k: test[k] for k in ("metric", "comparator", "change", "development")}}


def recent(db, cutoff):
    """Technical failures and economic observations have different meanings. Don't send untrusted logs."""
    rows = db.execute(
        """
        SELECT j.id, j.state, w.result FROM paper_job j LEFT JOIN paper_walk_result w ON w.job=j.id
        WHERE j.state IN ('DONE','FAILED') AND j.created<? AND j.request->>'researchDate'<?
          AND j.request->>'personalStudy' IS NULL
          AND json_type(j.request,'$.diagnosisTrial') IS NULL
          AND (j.request->>'crossSection'=1 OR j.request->>'dailyPython'=1)
        ORDER BY j.id DESC LIMIT 6
    """,
        (cutoff.isoformat(), str(cutoff.date())),
    )
    history = []
    for job, state, result in rows:
        if state == "FAILED":
            history.append(
                {"job": job, "reason": "研究执行失败，无可用结论，不据此判断策略效果"}
            )
            continue
        for study in json.loads(result or "{}").get("studies", {}).values():
            effect = study.get("revisionEffect") or {}
            if effect.get("created", "") >= cutoff.isoformat():
                continue
            checks = effect.get("development", {})
            if checks.get("fillDays") == 0:
                history.append({"job": job, "name": study.get("name"), "reason": check_reason(checks),
                                "fillDays": 0, "checked": checks.get("checked"), "missing": checks.get("missing")})
                continue
            execution = study.get("dailyExecution") or study.get("execution") or {}
            sample = execution.get("development") or {}
            if not complete(sample) or sample["end"] >= str(cutoff.date()):
                continue
            history.append(
                dict(
                    job=job,
                    name=study.get("name"),
                    through=sample["end"],
                    method=execution.get("method"),
                    days=sample["days"],
                    **previous_test(study, cutoff),
                    **{
                        s: {k: sample[s][k] for k in ("net", "fees", "fills")}
                        for s in SIDES
                    },
                )
            )
    return history
