"""Strategy-specific, dated daily shortlists and optional completed five-minute inputs."""
from contextlib import closing
import sqlite3
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..overnight.engine import expected_times
from ..overnight.store import OvernightStore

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


class UniverseScreen(BaseModel):
    model_config = ConfigDict(extra="forbid")
    filters: list[Bounds] = Field(max_length=12)
    rankBy: SignalField
    descending: bool
    count: int = Field(ge=1, le=6000)

    def select(self, rows):
        ranked = []
        for code, row in rows.items():
            rank = row.get(self.rankBy)
            if rank is None:
                continue
            for bound in self.filters:
                value = row.get(bound.field)
                if (value is None or bound.minimum is not None and value < bound.minimum
                        or bound.maximum is not None and value > bound.maximum):
                    break
            else:
                ranked.append((-rank if self.descending else rank, code))
        ranked.sort()
        return [code for _, code in ranked[:self.count]]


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


def minute_rows(root, day, codes):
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
    return result


class DatedSelection:
    def __init__(self, root, screen, mode):
        self.root, self.screen, self.mode = root, screen, mode
        self.sessions = {}

    def apply(self, rows, day):
        codes = self.screen.select(rows)
        if self.mode == "MARKET_MINUTE":
            minutes = minute_rows(self.root, day, codes)
            selected = {c: {**rows[c], **minutes[c]} for c in codes if c in minutes}
        else:
            selected = {c: rows[c] for c in codes}
        self.sessions[day] = dict(universe=len(rows), candidates=codes, ready=list(selected))
        return selected
