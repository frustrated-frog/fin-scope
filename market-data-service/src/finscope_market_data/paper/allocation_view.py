"""Read-only stock and strategy inputs for the common allocation engine."""
from datetime import date, datetime, time, timedelta
from hashlib import sha256
import re
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .. import expected_returns
from ..expected_returns import ForecastPolicy
from ..financial_statistics import SHANGHAI, daily_sample, session_return
from ..portfolio_allocation import AllocationPolicy, AllocationUnavailable, allocate
from ..portfolio_statistics import TRADING_YEAR, common_return_days


class AssetWeight(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    key: str = Field(min_length=1, max_length=20)
    current: float = Field(ge=0, le=1)
    budget: float = Field(default=1, gt=0, le=100)
    sector: str | None = Field(default=None, max_length=100)


class AllocationQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Literal["STOCK", "HISTORY", "FORWARD"]
    asOf: date
    days: int = Field(ge=30, le=1095)
    assets: list[AssetWeight] = Field(min_length=2, max_length=16)
    policy: AllocationPolicy
    forecast: ForecastPolicy | None = None

    @model_validator(mode="after")
    def validate_inputs(self):
        keys = [a.key for a in self.assets]
        pattern = r"(SH|SZ):[0-9]{6}" if self.source == "STOCK" else r"[1-9][0-9]{0,17}"
        if len(keys) != len(set(keys)) or not all(re.fullmatch(pattern, k) for k in keys):
            raise ValueError("标的必须唯一且与样本来源一致")
        if sum(a.current for a in self.assets) > 1 + 1e-9:
            raise ValueError("参考权重之和不能超过 100%")
        if self.asOf > datetime.now(SHANGHAI).date():
            raise ValueError("截止日不能晚于今天")
        if self.forecast:
            for view in self.forecast.views:
                if view.asset not in keys or (view.relativeTo is not None and
                        (view.relativeTo not in keys or view.relativeTo == view.asset)):
                    raise ValueError("观点必须引用当前组合内不同的标的")
        if self.source != "STOCK" and self.policy.sectorCap is not None:
            raise ValueError("行业上限适用于已确认行业归属的股票")
        return self


def ledger_sample(db, version, source, start, end):
    # Read only closing valuations. No replay, reconstruction or mark from the live book.
    lower = str(start - timedelta(days=10))
    upper = str(end + timedelta(days=1))
    if source == "HISTORY":
        rows = db.execute("""
            SELECT substr(p.value ->> '$.at',1,10), p.value ->> '$.equity'
            FROM paper_version v, json_each(v.history,'$.curve') p
            WHERE v.id=? AND p.value ->> '$.at' >= ? AND p.value ->> '$.at' < ?
            AND substr(p.value ->> '$.at',12,5)='15:00'""", (version, lower, upper))
    else:
        rows = db.execute("""
            SELECT substr(at,1,10), json_extract(point,'$.equity') FROM paper_point
            WHERE id=? AND at>=? AND at<? AND substr(at,12,5)='15:00'""", (version, lower, upper))
    closes = {}
    for stamp, equity in rows:
        day = date.fromisoformat(stamp)
        closes[day] = None if day in closes else equity
    return close_returns(closes, start)


def close_returns(closes, start):
    days = sorted(closes)
    sample = {}
    for prior, day in zip(days, days[1:]):
        if day >= start and closes[prior] is not None and closes[day] is not None:
            value = session_return(prior, day, closes[prior], closes[day])
            if value is not None:
                sample[day] = (prior, value)
    return sample


def analyze(lab, query):
    now = datetime.now(SHANGHAI)
    end = query.asOf
    if end == now.date() and now.time() < time(15):
        end -= timedelta(days=1)
    start = query.asOf - timedelta(days=query.days - 1)
    samples, bases = [], []
    if query.source == "STOCK":
        for asset in query.assets:
            bars = lab.index_store.daily_history_as_of(asset.key, str(end), query.days + 8) if lab.index_store else []
            sample, basis = daily_sample([b for b in bars if b.volume > 0], start, end, symbol=asset.key)
            samples.append(sample)
            bases.append(basis)
    else:
        with lab.db() as db:
            db.execute("BEGIN")
            samples = [ledger_sample(db, int(a.key), query.source, start, end) for a in query.assets]
        bases = [["收盘账本净值"] for _ in samples]
    days = common_return_days(*samples)
    columns = [dict(key=a.key, sector=a.sector, count=len(s), basis=b) for a, s, b in zip(query.assets, samples, bases)]
    coverage = dict(source=query.source, asOf=str(query.asOf), through=str(end), count=len(days),
                    first=str(samples[0][days[0]][0]) if days else None,
                    last=str(days[-1]) if days else None, assets=columns)
    if len(days) < 20:
        return dict(state="INSUFFICIENT_DATA", message=f"只有 {len(days)} 个共同日收益区间，至少需要 20 个。可延长区间或更换标的。", coverage=coverage)
    factors = []
    if query.forecast:
        intervals = [(samples[0][d][0], d) for d in days]
        matched, factors = expected_returns.factor_sample(lab.path.parent, intervals)
        coverage["assetDays"] = len(days)
        coverage["factorDays"] = len(matched)
        if len(matched) >= 20:
            days = [days[i] for i in matched]
            coverage.update(count=len(days), first=str(samples[0][days[0]][0]), last=str(days[-1]))
    matrix = np.array([[sample[d][1] for sample in samples] for d in days])
    digest = sha256()
    for asset in query.assets:
        digest.update((asset.key + "\n").encode())
    for day, row in zip(days, matrix):
        digest.update(f"{samples[0][day][0]}/{day}/{'/'.join(float(v).hex() for v in row)}\n".encode())
    coverage["digest"] = digest.hexdigest()
    current = [a.current for a in query.assets]
    args = (matrix, current, [a.budget for a in query.assets], [a.sector for a in query.assets], query.policy)
    forecast = query.forecast
    if forecast is None:
        try:
            return dict(state="READY", coverage=coverage, **allocate(*args))
        except AllocationUnavailable as error:
            return dict(state="UNAVAILABLE", message=str(error), coverage=coverage)

    keys = [a.key for a in query.assets]
    caps = expected_returns.cap_weights(lab.path.parent, keys, days[-1]) if forecast.prior == "MARKET_CAP" and query.source == "STOCK" else None
    scenarios = expected_returns.estimates(matrix, factors, keys, current, query.policy.riskFree, forecast, caps)
    selected = None
    for model, scenario in scenarios.items():
        if "annual" not in scenario:
            continue
        try:
            result = allocate(*args, annual_mean=scenario["annual"], forecast=forecast, with_frontier=model == forecast.model)
        except AllocationUnavailable as error:
            scenario["reason"] = str(error)
            continue
        target = result["target"]
        scenario["target"] = target
        scenario["netHorizonReturn"] = target["annualReturn"] * forecast.horizon / TRADING_YEAR - target["cost"]
        if model == forecast.model:
            selected = result
    blended = scenarios["BLACK_LITTERMAN"]
    if "prior" in blended:
        if blended["annual"] == blended["prior"]:
            blended["priorTarget"] = blended.get("target")
        else:
            try:
                baseline = allocate(*args, annual_mean=blended["prior"], forecast=forecast, with_frontier=False)
                blended["priorTarget"] = baseline["target"]
            except AllocationUnavailable as error:
                blended["priorReason"] = str(error)
    report = dict(model=forecast.model, horizon=forecast.horizon, scenarios=scenarios)
    if selected is None:
        return dict(state="UNAVAILABLE", message=scenarios[forecast.model]["reason"], coverage=coverage, forecast=report)
    return dict(state="READY", coverage=coverage, forecast=report, **selected)
