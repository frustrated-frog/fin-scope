"""Capital choices for new virtual research accounts."""
from math import isfinite

from pydantic import BaseModel, ConfigDict, Field

DEFAULT_CAPITAL = 1_000_000
MAX_CAPITAL = 10_000_000_000


class CapitalChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    capital: int | None = Field(ge=1, le=MAX_CAPITAL)
    reason: str = Field(min_length=1, max_length=550)

    def selected(self):
        return self.capital or DEFAULT_CAPITAL

    def terms(self):
        return dict(amount=self.selected(), reason=self.reason)


def capital_title(value):
    if not isfinite(value) or value <= 0:
        raise ValueError("虚拟研究本金无效")
    return f"{value / 10000:g}万" if value % 10000 == 0 else f"{value:,.2f}元"
