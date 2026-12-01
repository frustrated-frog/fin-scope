"""Read-only asset pricing over historical membership, adjusted closes and paper closing NAVs."""
from datetime import date, timedelta
import json
from math import expm1, log1p
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .. import pricing_attribution, factor_library, cross_section_pricing
from ..financial_statistics import daily_sample
from ..portfolio_statistics import TRADING_YEAR
from ..research_panel import PanelQuery, build_panel, stock_key
from ..risk_factors import SHANGHAI
from . import account_risk
from .allocation_view import ledger_sample


INDEX_NAMES = {"SH:000001": "上证指数", "SZ:399006": "创业板指", "SH:000300": "沪深300",
               "SZ:399001": "深证成指", "SH:000852": "中证1000"}


def asset_name(symbol, valuations):
    if symbol in INDEX_NAMES:
        return INDEX_NAMES[symbol]
    code = symbol[3:]
    return next((v[code][0] for v in reversed(valuations.values()) if code in v), symbol)


class Query(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    start: date
    end: date
    asset: str | None = Field(default=None, pattern=r"^(SH|SZ):[0-9]{6}$")
    account: int | None = Field(default=None, gt=0)
    annualRiskFree: float = Field(default=0., ge=0, le=.25)
    window: Literal[20, 40, 60] = 20
    universe: Literal["VALUATION", "DISCOVERY"] = "VALUATION"
    market: Literal["ALL", "SH", "SZ"] = "ALL"
    poolDay: date | None = None
    benchmark: Literal["SH:000300", "SH:000001", "SZ:399006"] = "SH:000300"

    @model_validator(mode="after")
    def validate_selection(self):
        if self.account and self.asset:
            raise ValueError("请选择单个研究对象")
        if not 0 <= (self.end-self.start).days <= 366 or self.poolDay and self.poolDay > self.end:
            raise ValueError("请选择一年以内的有效研究区间")
        return self


def account_sample(lab, query):
    holdings = {}
    fresh = set()
    with lab.db() as db:
        db.execute("BEGIN")
        row = db.execute("""SELECT a.book,json_extract(v.spec,'$.rule.name') FROM paper_account a
                            JOIN paper_version v ON a.id=v.id WHERE a.id=?""", (query.account,)).fetchone()
        if not row:
            raise HTTPException(404, "模拟账户不存在")
        book, name = json.loads(row[0]), row[1]
        returns = ledger_sample(db, query.account, "PAPER", query.start, query.end)
        for record in db.execute("""SELECT point FROM paper_point WHERE id=? AND at>=? AND at<?
                        AND substr(at,12,5)='15:00' ORDER BY at""",
                        (query.account, str(query.start-timedelta(days=10)), str(query.end+timedelta(days=1)))):
            point = json.loads(record[0])
            if point.get("stale") or point["equity"] <= 0:
                continue
            fresh.add(point["at"][:10])
            values, _, _ = account_risk.valuation(db, point, book)
            if values is not None:
                holdings[point["at"][:10]] = {stock_key(k): v/point["equity"] for k,v in values.items()}
    return {str(d): (str(p), r) for d,(p,r) in returns.items() if str(d) in fresh and str(p) in fresh}, holdings, name or f"账户 #{query.account}"


def analyze(lab, query, now):
    if query.end > now.astimezone(SHANGHAI).date():
        raise ValueError("截止日不能晚于今天")
    # Extra history allows opening holdings in new accounts to use earlier security-level estimates.
    warmup = max(query.end-timedelta(days=366), query.start-timedelta(days=2*query.window+20)
                 if not query.asset else query.start-timedelta(days=8))
    spec = PanelQuery(start=warmup, end=query.end, market=query.market, universe=query.universe,
                      poolDay=query.poolDay, benchmark=query.benchmark)
    panel = build_panel(lab.path.parent, lab.index_store, spec, now)
    rf = expm1(log1p(query.annualRiskFree)/TRADING_YEAR)
    curve = factor_library.series(lab.path.parent, panel, query, rf)
    first = str(query.start)
    rows = [r for r in curve if r["day"] >= first]
    study, name = None, None
    if query.account or query.asset:
        holdings = None
        if query.account:
            sample, holdings, name = account_sample(lab, query)
        else:
            bars = lab.index_store.daily_history_as_of(query.asset, str(query.end), (query.end-query.start).days+10)
            raw, _ = daily_sample([b for b in bars if b.volume > 0], query.start, query.end, symbol=query.asset)
            sample = {str(d): (str(prior), v) for d,(prior,v) in raw.items()}
            name = asset_name(query.asset, panel.fundamentals.valuations)
        study = pricing_attribution.study(curve, sample, first, rf, query.window, holdings, panel.returns)
    return dict(start=first, end=str(query.end), name=name, factors=factor_library.catalog(),
                factorVersion=factor_library.VERSION, rows=rows, study=study,
                crossSection=cross_section_pricing.study(panel, curve, query, rf) if study is None else None)
