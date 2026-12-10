"""Cross-sectional selection and whole-lot estimates on completed development bars."""
from collections import defaultdict
from math import isfinite, log
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..overnight.engine import expected_times
from .allocation_options import quote_cost
from .cross_targets import lot
from .investment_budget import target_shares

Metric = Literal["close", "amount", "cap", "pb", "pe", "roe", "netProfit", "operatingCashFlow",
                 "assetsStart", "assetsEnd", "cashConversion", "return20", "concentration20"]


class RangeFilter(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    field: Metric
    minimum: float | None = None
    maximum: float | None = None

    @model_validator(mode="after")
    def ordered(self):
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("下限大于上限")
        return self


class PairGap(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    field: Metric
    maximum: float = Field(ge=0)
    relative: bool = False  # For positive numbers: larger/smaller - 1.


class PairRule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rank_by: Metric
    same_industry: bool = False
    tails: int = Field(default=3, ge=2, le=10)
    gaps: list[PairGap] = Field(default_factory=list, max_length=8)


class SelectionPreview(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    clock: str = "14:45"
    filters: list[RangeFilter] = Field(default_factory=list, max_length=16)
    pair: PairRule | None = None
    slots: int = Field(default=3, ge=1, le=100)
    exposure: float = Field(default=1, gt=0, le=1)


def fields(bar):
    facts = getattr(bar, "researchFacts", {}) or {}
    quarter = next(iter(facts.get("quarters") or []), {})
    values = {**(facts.get("valuation") or {}), **(facts.get("filing") or {}), **quarter,
              "industry": facts.get("industry"), "close": bar.close, "amount": bar.amount}
    profit, cash = quarter.get("netProfit"), quarter.get("operatingCashFlow")
    if profit is not None and profit > 0 and cash is not None:
        values["cashConversion"] = cash / profit
    candles = (getattr(bar, "dailyWindow", None) or [])[-21:]
    if len(candles) == 21 and all(c.get("close") and c["close"] > 0 and c["at"] <= bar.observed_at.isoformat() for c in candles):
        prices = [c["close"] for c in candles]
        values["return20"] = prices[-1] / prices[0] - 1
        gains = [max(0., log(b / a)) for a, b in zip(prices, prices[1:])]
        if sum(gains):
            values["concentration20"] = max(gains) / sum(gains)
    return values


def affordable(code, price, budget):
    if price is None or not isfinite(price) or price <= 0:
        return 0
    shares = target_shares(code, 1., budget, price)
    while shares and shares * price + sum(quote_cost(shares, price)) > budget:
        shares -= lot(code)
    return shares


def gap(a, b, rule):
    left, right = a.get(rule.field), b.get(rule.field)
    if left is None or right is None:
        return float("inf")
    if rule.relative:
        return max(left, right) / min(left, right) - 1 if min(left, right) > 0 else float("inf")
    return abs(left - right)


def paired(rows, lots, rule, slots):
    ordered = sorted((v[rule.rank_by], c) for c, v in rows.items() if v.get(rule.rank_by) is not None)
    n = len(ordered) // rule.tails
    edges = [(low, high) for v, low in ordered[:n] for w, high in ordered[len(ordered)-n:] if w > v]
    stages = [dict(rule="分组", edges=len(edges))]
    if rule.same_industry:
        edges = [(a, b) for a, b in edges if rows[a].get("industry") and rows[a]["industry"] == rows[b].get("industry")]
        stages.append(dict(rule="同行业", edges=len(edges)))
    for g in rule.gaps:
        edges = [(a, b) for a, b in edges if gap(rows[a], rows[b], g) <= g.maximum]
        stages.append(dict(rule=g.field, edges=len(edges)))
    edges = [(a, b) for a, b in edges if lots[a] and lots[b]]
    stages.append(dict(rule="两边可买整手", edges=len(edges)))
    edges.sort(key=lambda pair: (*[gap(rows[pair[0]], rows[pair[1]], g) for g in rule.gaps], *pair))
    used, picks = set(), []
    for a, b in edges:
        if a not in used and b not in used:
            picks.append(dict(low=a, high=b, lowShares=lots[a], highShares=lots[b]))
            used.update((a, b))
            if len(picks) >= slots:
                break
    return dict(ranked=len(ordered), stages=stages, pairs=picks)


def preview(panel, spec, capital):
    if spec.clock not in expected_times("15:00"):
        raise ValueError("请选择已完成五分钟线的时刻")
    sessions = defaultdict(dict)
    for code, bars in panel.items():
        for bar in bars:
            day = bar.observed_at.date().isoformat()
            rows = sessions[day]
            if bar.observed_at.strftime("%H:%M") == spec.clock:
                rows[code] = fields(bar)
    budget = capital * spec.exposure / spec.slots
    days = []
    for day, rows in sorted(sessions.items()):
        counts = []
        before = len(rows)
        for f in spec.filters:
            valid = {c: v for c, v in rows.items() if v.get(f.field) is not None}
            rows = {c: v for c, v in valid.items() if (f.minimum is None or v[f.field] >= f.minimum)
                    and (f.maximum is None or v[f.field] <= f.maximum)}
            counts.append(dict(field=f.field, missing=before - len(valid), remaining=len(rows)))
            before = len(rows)
        lots = {c: affordable(c, v["close"], budget) for c, v in rows.items()}
        days.append(dict(day=day, quoted=len(sessions[day]), filters=counts, eligible=len(rows),
                         affordable=sum(q > 0 for q in lots.values()), shares=lots,
                         pairing=paired(rows, lots, spec.pair, spec.slots) if spec.pair else None))
    return dict(clock=spec.clock, seatBudget=budget, sessions=len(days),
                daysWithCandidates=sum(bool(d["eligible"]) for d in days),
                daysWithPairs=sum(bool(d["pairing"]["pairs"]) for d in days) if spec.pair else None, days=days)
