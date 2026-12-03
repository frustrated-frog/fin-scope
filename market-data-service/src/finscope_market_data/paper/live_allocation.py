"""Apply an actual forward-only model decision inside the frozen portfolio's risk budget."""
from datetime import datetime
from math import sqrt
from statistics import pstdev
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import allocation_options, alpha, investment_budget
from .engine import COMMISSION_RATE, INTERVAL, MIN_COMMISSION, SELL_TAX, SHANGHAI, position_details


class BudgetChoice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    code: str
    percentOfCeiling: int = Field(ge=0, le=100)
    reason: str = Field(min_length=1, max_length=200)


class AllocationDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    model: str = Field(min_length=1, max_length=100)
    stance: Literal["ALLOCATE", "WAIT"]
    reason: str = Field(min_length=1, max_length=8000)
    items: list[BudgetChoice] = Field(max_length=10)


class OptionDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    model: str = Field(min_length=1, max_length=100)
    option: Literal["HOLD", "PARTIAL", "FULL"]
    reason: str = Field(min_length=1, max_length=8000)


def request_decision(url, evidence):
    response = httpx.post(url, json=evidence, timeout=45)
    response.raise_for_status()
    schema = OptionDecision if "alternatives" in evidence else AllocationDecision
    return schema.model_validate(response.json()["data"])


def unavailable(exc):
    if isinstance(exc, ValidationError):
        failure = exc.errors(include_input=False)[0]
        cause = f"模型答复字段 {'.'.join(map(str, failure['loc']))} 校验失败（{failure['type']}）"
    elif isinstance(exc, httpx.HTTPStatusError):
        cause = f"决策服务返回 HTTP {exc.response.status_code}"
    elif isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        cause = "决策响应超时"
    else:
        cause = f"决策不可用（{type(exc).__name__}）"
    return cause + "，暂停加仓，继续执行已有减仓与风控"


def observation(series, window):
    bar = series[-1]
    closes = [v["close"] for v in getattr(bar, "dailyWindow", ())[-(window+1):]]
    values = [b / a - 1 for a, b in zip(closes, closes[1:])]
    return dict(price=bar.close, lastBarReturn=round(bar.close / bar.open - 1, 6),
                completedDays=len(closes), dailyMomentum=round(closes[-1] / closes[0] - 1, 6) if values else None,
                annualVol=round(pstdev(values)*sqrt(252), 6) if values else None)


class LiveAllocation:
    def __init__(self, runtime, recipe, url, *, ask=request_decision, clock=None, use_daily_signals=False, rule_only=False, lot_only=False, lot_gate=False):
        self.runtime = runtime
        self.recipe = recipe
        self.url = url
        self.use_daily_signals = use_daily_signals
        self.rule_only = rule_only
        self.lot_only = lot_only
        self.lot_gate = lot_gate
        self.ask = ask
        self.clock = clock or (lambda: datetime.now(SHANGHAI))

    def decide(self, histories, book, end, equity):
        if self.use_daily_signals:
            return self.decide_options(histories, book, end, equity)
        weights, scores = self.runtime.decide(histories, book, end, equity)
        selection = book.get("strategyState", {}).get("selection", {})
        if selection.get("at") != end.isoformat() or selection.get("skipped"):
            return weights, scores
        ceilings = selection["targets"].copy()
        positions = position_details(book, end)
        observed = list(dict.fromkeys([*ceilings, *positions, *sorted(scores, key=scores.get, reverse=True)[:6]]))
        rows = {c: dict(**observation(histories[c], self.recipe.window), score=scores.get(c), ceiling=ceilings.get(c, 0.))
                for c in observed if c in histories}
        evidence = dict(at=end.isoformat(), family=self.recipe.family, equity=equity, cash=book["cash"],
                        positions=positions, candidates=rows, ceilings=ceilings, risk=selection.get("risk", {}),
                        peakEquity=book.get("riskState", {}).get("peak", equity), limits=self.recipe.model_dump(),
                        fees=dict(minCommission=MIN_COMMISSION, commissionRate=COMMISSION_RATE, sellTax=SELL_TAX))
        audit = dict(evidence=evidence, ceilings=ceilings)
        try:
            answer = self.ask(self.url, evidence)
            expected = set(ceilings) if answer.stance == "ALLOCATE" else set()
            if {v.code for v in answer.items} != expected or len(answer.items) != len(expected):
                raise ValueError("清单与冻结的候选上限不一致")
            if self.clock() >= end + INTERVAL:
                raise TimeoutError("决策已跨过当前五分钟窗口")
            audit.update(answer.model_dump())
        except (httpx.HTTPError, ValueError, KeyError, TypeError, TimeoutError) as exc:
            audit.update(stance="UNAVAILABLE", reason=unavailable(exc), error=type(exc).__name__)
        audit["answeredAt"] = self.clock().isoformat()
        selection["ai"] = audit
        if audit["stance"] == "ALLOCATE":
            proposed = {v.code: ceilings[v.code]*v.percentOfCeiling/100 for v in answer.items}
            audit["proposed"] = proposed
            selection["targets"], selection["risk"] = investment_budget.risk_of(proposed, histories, self.recipe, cap=True)
            return selection["targets"], scores
        selection.update(targets={}, risk={}, skipped=audit["reason"])
        self.pause_buys(book, positions)
        return {}, scores

    @staticmethod
    def pause_buys(book, positions):
        for code, leg in (book.get("rebalancePlan") or {}).get("legs", {}).items():
            shares = positions.get(code, {}).get("shares", 0)
            if leg["target"] > shares:
                leg["target"] = shares
        book["pending"] = [o for o in book["pending"] if o["side"] != "BUY"]

    def decide_options(self, histories, book, end, equity):
        signals = alpha.active_signals(book, end)
        base = book["selectionBase"]
        # The frozen strategy sizes today's eligible names using this account's current buying power.
        # Restrict membership to the issued cohort before applying current liquidity/risk checks.
        matching = []
        for c in base:
            if c in signals and c in histories:
                daily = getattr(histories[c][-1], "dailyWindow", ())
                if daily and daily[-1]["at"][:10] == signals[c]["featureDay"]:
                    matching.append(c)
        book["selectionBase"] = matching
        try:
            _, scores = self.runtime.decide(histories, book, end, equity)
        finally:
            book["selectionBase"] = base
        selection = book.get("strategyState", {}).get("selection", {})
        if selection.get("at") != end.isoformat():
            return {}, scores
        positions = position_details(book, end)
        cause = selection.get("skipped")
        if not matching:
            cause = "等待有效信号与同批次的日线数据"
        ceilings = investment_budget.current_weights(book) if cause else selection["targets"].copy()
        refs = book.get("dailyAlphaReferences", {})
        options = allocation_options.build(book, ceilings, signals, histories, self.recipe, end, refs)
        if cause:
            for option in options[1:]:
                option["blocked"] = cause
        signal_at = book.get("dailyAlpha", {}).get("at")
        selection.update(signals=signals, signalAt=signal_at)
        candidates = {}
        for c in sorted(set(signals) | set(positions) | set(ceilings)):
            signal = signals.get(c)
            quote = observation(histories[c], self.recipe.window) if c in histories else {"price":None}
            candidates[c] = dict(**quote, score=signal["score"] if signal else None, ceiling=ceilings.get(c, 0.),
                                 referencePrice=refs.get(signal["id"]) if signal else None,
                                 signal={k:signal[k] for k in ("group","formationPrice","expectedReturn","expectedExcess",
                                         "confidence","sampleDays","blocks","expires")} if signal else None)
        for c, pos in positions.items():
            pos["weight"] = pos["shares"] * book["marks"][c] / equity
        previous = book.get("lastAllocation")
        evidence = dict(at=end.isoformat(), family=self.recipe.family, cash=book["cash"], equity=equity,
                        positions=positions, candidates=candidates, ceilings=ceilings, signalAt=signal_at,
                        featureDay=book.get("dailyAlpha", {}).get("featureDay"), previous=previous,
                        riskState=book.get("riskState", {}), limits=self.recipe.model_dump(),
                        alternatives=options)
        selected = allocation_options.rule_choice(options)
        if self.lot_only:
            selection.pop("studyBlocked", None)
            from .continuous_comparison import lot_choice
            selected = (options[0] if cause else
                        lot_choice(book, ceilings, signals, histories, self.recipe, end, refs, options[0]))
            selection["optionEconomics"] = {k: selected[k] for k in ("net", "cost", "annualVol", "riskPenalty")}
            reason = "按同批候选的排序与整手可买性配仓，预期收益只记录；保留交易和风险约束"
            if self.lot_gate:
                buys = any(leg["delta"] > 0 for leg in selected["changes"])
                net = selected["net"]
                if buys and (net is None or net <= 0):
                    selection["studyBlocked"] = dict(shares=selected["shares"], net=net)
                    selected = options[0]
                    reason = "同一整手方案未通过原预期净增益门槛，维持原仓"
                else:
                    reason = "按同一整手分配方案执行，并使用原预期净增益门槛"
        elif self.rule_only:
            selection["optionEconomics"] = {k:selected[k] for k in ("net","cost","annualVol","riskPenalty")}
            reason = "按预计净增益扣除增量风险代价排序，同值优先维持原仓"
        else:
            audit = dict(evidence=evidence, ceilings=ceilings, items=[])
            selection["ai"] = audit
            try:
                answer = self.ask(self.url, evidence)
                if not isinstance(answer, OptionDecision):
                    raise ValueError("模型未选择候选方案")
                selected = next(o for o in options if o["key"] == answer.option)
                audit.update(option=selected["key"], proposed=selected["weights"], model=answer.model, modelReason=answer.reason)
                if selected["blocked"]:
                    raise ValueError(selected["blocked"])
                if self.clock() >= end + INTERVAL:
                    raise TimeoutError("模型答复超过五分钟窗口")
                reason = answer.reason
                audit.update(stance="ALLOCATE", reason=reason)
            except (httpx.HTTPError, ValueError, KeyError, TypeError, TimeoutError) as exc:
                reason = selected.get("blocked") or unavailable(exc)
                audit.update(stance="UNAVAILABLE", reason=reason, error=type(exc).__name__)
                selection.update(targets={}, skipped=reason)
                self.pause_buys(book, positions)
                book["lastAllocation"] = dict(at=end.isoformat(), signalAt=signal_at, cash=book["cash"], equity=equity,
                                              option=None, positions={c:p["shares"] for c,p in positions.items()})
                return {}, scores
            finally:
                audit["answeredAt"] = self.clock().isoformat()
        selection.pop("skipped", None)
        selection.update(option=selected["key"], optionReason=reason, targets=selected["weights"],
                         targetShares=selected["shares"], risk=investment_budget.risk_of(selected["weights"],histories,self.recipe)[1])
        book["lastAllocation"] = dict(at=end.isoformat(), signalAt=signal_at, cash=book["cash"], equity=equity,
                                      option=selected["key"], positions={c:p["shares"] for c,p in positions.items()})
        return selected["weights"], scores
