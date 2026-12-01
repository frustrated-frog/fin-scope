"""Point-in-time daily stock features projected from immutable discovery reports."""

from datetime import date, datetime, time
from functools import lru_cache
import json
from math import isfinite
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict

ZONE = ZoneInfo("Asia/Shanghai")
# The archived "relative_momentum_20" is calculated as close / close[-21] - 1.
FEATURES = (
    ("return_1", "日涨跌", "%"), ("momentum_5", "5 日动量", "%"),
    ("relative_momentum_20", "20 日动量", "%"), ("momentum_60", "60 日动量", "%"),
    ("volatility_20", "20 日日波动", "%"), ("drawdown_60", "60 日最大回撤", "%"),
    ("amount_ratio_20", "成交额比", "倍"),
)


class MatrixQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    day: date | None = None
    asOf: datetime | None = None


def local(at):
    return at.astimezone(ZONE) if at.tzinfo else at.replace(tzinfo=ZONE)


def number(value):
    return value if type(value) in (float, int) and isfinite(value) else None


@lru_cache(maxsize=8)
def _slice(path: Path, revision: int):
    report = json.loads(path.read_bytes())
    if report["as_of_date"] != path.stem:
        raise ValueError(f"{path.stem} 归档日期与文件名不符")
    close = datetime.combine(date.fromisoformat(path.stem), time(15), ZONE)
    available = max(local(datetime.fromisoformat(report["retrieved_at"])), close)
    rows = {}
    industry_names = {s["name"] for s in report.get("sectors", []) if s.get("category") == "INDUSTRY"}
    for item in report["candidates"]:
        code = item["code"]
        factors = item.get("factors") or {}
        confirmed = industry_names.intersection(item.get("sector_names") or [])
        rows[code] = dict(technicalDay=path.stem, industry=next(iter(confirmed)) if len(confirmed) == 1 else None, code=code, name=item.get("name"), price=number(item.get("price")),
                          sectors=item.get("sector_names") or [],
                          values={key: number(factors.get(key)) for key, _, _ in FEATURES})
    return dict(day=path.stem, availableAt=available.isoformat(), version=report.get("policy_version"),
                fingerprint=report.get("data_fingerprint"), rows=list(rows.values()))


@lru_cache(maxsize=4096)
def _summary(path, revision):
    sample = _slice(path, revision)
    return sample["availableAt"], len(sample["rows"])


def _available(directory, start, end, as_of):
    cutoff = local(as_of)
    for path in sorted(directory.glob("????-??-??.json")):
        if start <= path.stem <= min(end, cutoff.date().isoformat()):
            revision = path.stat().st_mtime_ns
            published, count = _summary(path, revision)
            if published <= cutoff.isoformat():
                yield path, revision, count


def slices(directory, start, end, as_of):
    """Yield date × stock × feature slices whose frozen report was available at the cutoff."""
    for path, revision, _ in _available(directory, start, end, as_of):
        yield _slice(path, revision)


def query(directory, request, now):
    cutoff = min(local(request.asOf or now), local(now))
    timeline = []
    selected = None
    chosen = None
    for path, revision, count in _available(directory, "", cutoff.date().isoformat(), cutoff):
        timeline.append(dict(day=path.stem, count=count))
        if request.day is None or path.stem == request.day.isoformat():
            chosen = (path, revision)
    if chosen:
        selected = _slice(*chosen)
    rows = selected["rows"] if selected else []
    fields = [dict(key=k, label=label, unit=unit, count=sum(r["values"][k] is not None for r in rows))
              for k, label, unit in FEATURES]
    return dict(day=selected["day"] if selected else None, availableAt=selected["availableAt"] if selected else None,
                version=selected["version"] if selected else None, fingerprint=selected["fingerprint"] if selected else None,
                timeline=timeline, fields=fields, rows=rows)
