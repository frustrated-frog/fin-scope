"""Apply an actual forward-only model decision inside the frozen portfolio's risk budget."""
from datetime import datetime
from math import sqrt
from statistics import pstdev
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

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
    reason: str = Field(min_length=1, max_length=400)
    items: list[BudgetChoice] = Field(max_length=10)


def request_decision(url, evidence):
    response = httpx.post(url, json=evidence, timeout=45)
    response.raise_for_status()
    return AllocationDecision.model_validate(response.json()["data"])


def observation(series, window):
    bar = series[-1]
    closes = [v["close"] for v in getattr(bar, "dailyWindow", ())[-(window+1):]]
    values = [b / a - 1 for a, b in zip(closes, closes[1:])]
    return dict(price=bar.close, lastBarReturn=round(bar.close / bar.open - 1, 6),
                completedDays=len(closes), dailyMomentum=round(closes[-1] / closes[0] - 1, 6) if values else None,
                annualVol=round(pstdev(values)*sqrt(252), 6) if values else None)


class LiveAllocation:
    def __init__(self, runtime, recipe, url, *, ask=request_decision, clock=None):
        self.runtime = runtime
        self.recipe = recipe
        self.url = url
        self.ask = ask
        self.clock = clock or (lambda: datetime.now(SHANGHAI))

    def decide(self, histories, book, end, equity):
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
            audit.update(stance="UNAVAILABLE", reason="模型决策未按时通过校验，本轮暂停加仓。", error=type(exc).__name__)
        audit["answeredAt"] = self.clock().isoformat()
        selection["ai"] = audit
        if audit["stance"] == "ALLOCATE":
            selection["targets"] = {v.code: ceilings[v.code]*v.percentOfCeiling/100 for v in answer.items}
            return selection["targets"], scores
        selection.update(targets={}, skipped=audit["reason"])
        # Older buys must not keep increasing risk while the model is observing.
        for code, leg in (book.get("rebalancePlan") or {}).get("legs", {}).items():
            shares = positions.get(code, {}).get("shares", 0)
            if leg["target"] > shares:
                leg["target"] = shares
        book["pending"] = [o for o in book["pending"] if o["side"] != "BUY"]
        return {}, scores
