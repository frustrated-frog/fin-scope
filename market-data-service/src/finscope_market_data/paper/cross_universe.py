"""Strategy-specific, dated daily shortlists and optional completed five-minute inputs."""
from collections import Counter
from contextlib import closing
import sqlite3
from typing import Literal

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..factor_evaluation import industry_percentiles, scores
from ..overnight.engine import expected_times
from ..overnight.store import OvernightStore
from . import cross_minutes

SignalField = Literal["cap", "pe", "pb", "roe", "revenue", "earnings_yoy", "filing_age",
                      "return_1", "momentum_5", "relative_momentum_20", "momentum_60", "volatility_20",
                      "drawdown_60", "avg_amount_20", "amount_ratio_20", "cash_conversion_ttm",
                      "accruals_to_assets", "asset_growth_yoy", "cash_roa_ttm", "profitable_quarters"]
Mode = Literal["MARKET_DAILY", "MARKET_MINUTE"]


class Bounds(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    field: SignalField
    minimum: float | None
    maximum: float | None

    @model_validator(mode="after")
    def ordered(self):
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("初筛下限不能大于上限")
        return self


class FactorWeight(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    field: SignalField
    weight: float = Field(ge=-100, le=100)


class UniverseScreen(BaseModel):
    model_config = ConfigDict(extra="forbid")
    filters: list[Bounds] = Field(max_length=12)
    rankBy: SignalField
    descending: bool
    count: int = Field(ge=1, le=6000)

    factors: list[FactorWeight] = Field(default_factory=list, max_length=8)
    industryRelative: bool = False

    @model_validator(mode="after")
    def unique_components(self):
        if len({f.field for f in self.factors}) != len(self.factors) or any(f.weight == 0 for f in self.factors):
            raise ValueError("组合因子须互不重复且权重非零")
        return self

    def ranked(self, rows):
        eligible = {}
        for code, row in rows.items():
            for bound in self.filters:
                value = row.get(bound.field)
                if (value is None or bound.minimum is not None and value < bound.minimum
                        or bound.maximum is not None and value > bound.maximum):
                    break
            else:
                eligible[code] = row
        if self.factors or self.industryRelative:
            values = self.composite(eligible)
        else:
            values = {c: r[self.rankBy] for c, r in eligible.items() if r.get(self.rankBy) is not None}
        direction = -1 if self.descending else 1
        return sorted(values.items(), key=lambda pair: (direction * pair[1], pair[0]))[:self.count]

    def select(self, rows):
        return [code for code, _ in self.ranked(rows)]

    def composite(self, eligible):
        factors = self.factors or [FactorWeight(field=self.rankBy, weight=1)]
        keys = [f.field for f in factors]
        frame = pd.DataFrame.from_dict(eligible, orient="index", columns=[*keys, "industry"]).dropna(subset=keys)
        if self.industryRelative:
            frame = frame[frame.industry.notna() & ~frame.industry.isin(["", "未知", "未分类"])]
        if frame.empty:
            return {}
        total = sum(abs(f.weight) for f in factors)
        combined = pd.Series(0., index=frame.index)
        for factor in factors:
            if self.industryRelative:
                values = industry_percentiles(frame[factor.field], frame.industry)
            else:
                values = scores(frame, factor.field, "STANDARD")
            combined = combined + values * (factor.weight / total)
        return combined.dropna().to_dict()


# A signal uses the same day's completed sessions only. Orders first become eligible next morning.
CLOCKS = expected_times("15:00")


def minute_features(bars):
    if tuple(b.ended_at.strftime("%H:%M") for b in bars) != CLOCKS:
        return None
    amount = sum(b.amount for b in bars)
    if amount <= 0:
        return None
    high, low = max(b.high for b in bars), min(b.low for b in bars)
    close = bars[-1].close
    return dict(minute_closes=[b.close for b in bars], minute_amounts=[b.amount for b in bars],
                minute_return_30=close / bars[-7].close - 1,
                minute_amount_share_30=sum(b.amount for b in bars[-6:]) / amount,
                minute_close_location=(close - low) / (high - low) if high > low else None)


def minute_rows(root, day, codes, *, partials=None):
    path = root / "overnight-research.db"
    result = {}
    if not codes or not path.is_file():
        return result
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=15)) as db:
        db.execute("BEGIN")
        for code in codes:
            symbol = code + (".SH" if code.startswith("6") else ".SZ")
            bars = OvernightStore.read_research_bars(db, symbol, day + "T09:35:00", day + "T15:00:00")
            facts = minute_features(bars)
            if facts is not None:
                result[code] = facts
            elif partials is not None and bars:
                partials[day, code] = bars
    return result


class DatedSelection:
    def __init__(self, root, screen, mode):
        self.root, self.screen, self.mode = root, screen, mode
        self.sessions = {}

    def shortlist(self, rows, day):
        ranked = self.screen.ranked(rows)
        self.sessions[day] = dict(universe=len(rows), candidates=[c for c, _ in ranked], ready=[])
        if self.screen.factors or self.screen.industryRelative:
            return {c: dict(rows[c], screen_score=value) for c, value in ranked}
        return {c: rows[c] for c, _ in ranked}

    def complete(self, frames, *, fill=False, seconds=300):
        missing = {}
        for day, rows in frames.items():
            if self.mode != "MARKET_MINUTE":
                self.sessions[day]["ready"] = list(rows)
                continue
            options = {"partials": missing} if fill else {}
            minutes = minute_rows(self.root, day, list(rows), **options)
            for code in rows:
                if code in minutes:
                    rows[code] = {**rows[code], **minutes[code]}
                elif fill:
                    missing.setdefault((day, code), [])
        if self.mode != "MARKET_MINUTE":
            return
        additions, errors = cross_minutes.supplement(self.root, missing, minute_features, seconds=seconds)
        for day, rows in frames.items():
            counts = Counter()
            added = 0
            for code in list(rows):
                key = day, code
                if key in additions:
                    rows[code] = {**rows[code], **additions[key]}
                    added += 1
                elif "minute_return_30" not in rows[code]:
                    rows.pop(code)
                    counts[errors.get(key, "NO_ARCHIVE")] += 1
            self.sessions[day].update(ready=list(rows), supplemented=added, minuteGaps=dict(counts))

    def apply(self, rows, day, *, fill=False):
        frame = self.shortlist(rows, day)
        self.complete({day: frame}, fill=fill, seconds=180)
        return frame
