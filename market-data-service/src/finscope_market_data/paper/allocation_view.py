"""Read-only stock and strategy inputs for the common allocation engine."""
from datetime import date, datetime, time, timedelta
from hashlib import sha256
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..financial_statistics import SHANGHAI, daily_sample, session_return
from ..portfolio_allocation import AllocationPolicy, AllocationUnavailable, allocate
from ..portfolio_statistics import common_return_days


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
    matrix = [[sample[d][1] for sample in samples] for d in days]
    digest = sha256()
    for asset in query.assets:
        digest.update((asset.key + "\n").encode())
    for day, row in zip(days, matrix):
        digest.update(f"{samples[0][day][0]}/{day}/{'/'.join(float(v).hex() for v in row)}\n".encode())
    coverage["digest"] = digest.hexdigest()
    try:
        result = allocate(matrix, [a.current for a in query.assets], [a.budget for a in query.assets],
                          [a.sector for a in query.assets], query.policy)
    except AllocationUnavailable as error:
        return dict(state="UNAVAILABLE", message=str(error), coverage=coverage)
    return dict(state="READY", coverage=coverage, **result)
