"""Explicit bounded collection only. Older inputs never update an existing strategy or its data."""
import argparse
import asyncio
from datetime import date, datetime
import logging
from math import isfinite
from pathlib import Path

from ..models import StockSymbol
from ..paper import cross_experiment_archive as sealed
from ..providers.base import ProviderError
from ..providers.http import ProviderHttpClient
from ..providers.research_distributions import distributions
from ..providers.research_history import early_valuation, quality_partition
from ..providers.tencent_daily import TencentDailyBarProvider
from . import archive, early_protocol as spec, quality_inputs

LOG = logging.getLogger(__name__)
CODES = ("000300", "510300", "510880", "512890")
SUSPENSION = "2021-10-22"
# Cash per unit, Shanghai ex date. Source and 512890 split notice are in the protocol.
CASH = {"510300": {"2019-01-16": .059, "2019-12-11": .062, "2021-01-18": .072},
        "510880": {"2019-01-16": .098, "2020-01-17": .144, "2021-01-18": .141}}


def required():
    keys = {("valuation", day) for day in spec.months()}
    for day in spec.snapshots():
        periods = quality_inputs.periods(day)
        keys.update(("income", d) for d in periods)
        keys.update(("cash", d) for d in periods[:3])
    return ([("reference", c) for c in CODES] + [("actions", str(y)) for y in range(2018, 2022)] + sorted(keys))


def reference_days(code):
    return [d for d in spec.sessions() if code != "512890" or d >= "2019-01-18" and d != SUSPENSION]


def validate(kind, day, values):
    if not values:
        raise ValueError("缺少早期截面")
    if kind == "reference":
        if (sorted(values) != reference_days(day)
                or not all(isfinite(v) and v > 0 for v in values.values())):
            raise ValueError(f"{day} 历史基准报价或日期与交易所日历不符")
    elif kind == "actions":
        dates = set(spec.sessions())
        if any(not v["ex"].startswith(day) or v["ex"] not in dates or
               any(not isfinite(v[k]) or v[k] < 0 for k in ("cash", "shares")) for v in values):
            raise ValueError("早期分配方案错期或金额无效")
    elif kind == "valuation":
        if len(values) < 3000 or any(len(v) != 5 or v[4] is not None and not isfinite(v[4]) for v in values.values()):
            raise ValueError(f"{day} 月末估值不完整")
        quality_inputs.validate({k: v[:4] for k, v in values.items()}, "ratios")
    else:
        quality_inputs.validate(values, kind)


def path(root, kind, day):
    return spec.folder(root) / "inputs" / kind / (day + ".json")


def identity(kind, day):
    return dict(version=spec.VERSION, kind=kind, day=day)


def read(root, kind, day):
    part = path(root, kind, day)
    if part.is_symlink() or not part.is_file() or part.stat().st_size > 8 * 1024**2:
        raise ValueError(f"缺少有效早期输入 {kind} {day}")
    item = sealed.read(part, identity(kind, day))
    validate(kind, day, item["result"])
    return item


def load(root):
    inputs, sources = {}, []
    for kind, key in required():
        part = read(root, kind, key)
        values = part["result"]
        sources.append(dict(kind=kind, day=key, digest=part["digest"], count=len(values)))
        inputs[kind, key] = values
        if kind == "valuation":
            inputs["ratios", key] = {k: v[:4] for k, v in values.items()}
    return inputs, sources


async def reference(http, code):
    source = TencentDailyBarProvider(http=http)
    symbol = StockSymbol(code=code, market="SH")
    result = {}
    for end in (date(2019, 12, 31), spec.LAST):
        batch = await source.historical_closes(symbol, end, 590)
        for stamp, close in batch.items():
            if stamp > str(end) or stamp in result and result[stamp] != close:
                raise ValueError("历史基准跨页日期或价格冲突")
            if stamp >= str(spec.FIRST):
                result[stamp] = close
    return result


async def fetch(http, kind, day):
    if kind == "actions":
        return await distributions(http, date(int(day), 1, 1), date(int(day), 12, 31))
    if kind == "reference":
        return await reference(http, day)
    if kind == "valuation":
        return await early_valuation(http, date.fromisoformat(day))
    return await quality_partition(http, kind, date.fromisoformat(day))


async def collect(root):
    http = ProviderHttpClient(timeout_seconds=20, minimum_interval_seconds=.6)
    try:
        for kind, stamp in required():
            output = path(root, kind, stamp)
            if output.exists() or output.is_symlink():
                read(root, kind, stamp)
                continue
            for attempt in range(3):
                try:
                    data = await fetch(http, kind, stamp)
                    break
                except ProviderError as exc:
                    if not exc.retryable or attempt == 2:
                        raise
                    await asyncio.sleep(4 << attempt)
            validate(kind, stamp, data)
            sealed.publish(output, identity(kind, stamp), datetime.now(archive.ZONE), data)
            LOG.info("%s %s 已归档 %d 条", kind, stamp, len(data))
    finally:
        await http.aclose()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="单独采集 2018 至 2021 早期对照所需的指数、基金、分配、估值与财报")
    cli.add_argument("--root", type=Path, default=Path("data"))
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(collect(cli.parse_args().root))
