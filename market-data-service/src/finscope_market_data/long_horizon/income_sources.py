"""Archive earlier exchange dates, fund prices and implemented stock distributions separately."""
import argparse
import asyncio
from datetime import date, datetime
import logging
from math import isfinite
from pathlib import Path
from zipfile import ZipFile

from ..paper import cross_experiment_archive as sealed
from ..providers.base import ProviderError
from ..providers.http import ProviderHttpClient
from ..providers.research_distributions import distributions
from ..providers.tencent_daily import TencentDailyBarProvider
from ..models import StockSymbol
from . import archive, early_supplement, income_protocol as spec

LOG = logging.getLogger(__name__)
CODES = ("000300", "510300", "510880")
CASH = {"510300": {"2014-01-21": .048, "2015-01-20": .035, "2016-01-20": .051,
                   "2017-01-23": .055, "2018-01-23": .046},
        "510880": {"2014-01-21": .059, "2015-01-20": .08, "2016-01-20": .05,
                   "2017-01-23": .091, "2018-01-23": .109}}


def sessions(root):
    with ZipFile(early_supplement.verified_file(root)) as package:
        raw = early_supplement.read(package, "calendars/day.txt", 100_000)
    days = [d for d in raw.decode().splitlines() if spec.FIRST <= d <= spec.LAST]
    counts = tuple(sum(d.startswith(str(y)) for d in days) for y in range(2010, 2018))
    if (days != sorted(set(days)) or counts != spec.ANNUAL or days[0] != spec.FIRST or days[-1] != spec.LAST
            or any(date.fromisoformat(d).weekday() > 4 for d in days)):
        raise ValueError("长期历史交易日不完整")
    return days


def required():
    return [("reference", code) for code in CODES] + [("actions", str(y)) for y in range(2010, 2018)]


def path(root, kind, key):
    return spec.folder(root) / "inputs" / kind / (key + ".json")


def identity(kind, key):
    return dict(version=spec.VERSION, kind=kind, key=key)


def validate(kind, key, rows, days):
    if kind == "reference":
        expected = [d for d in days if key == "000300" or d >= spec.SPANS["past"][0]]
        if sorted(rows) != expected or not all(isfinite(v) and v > 0 for v in rows.values()):
            raise ValueError(f"{key} 历史参照与市场交易日不同")
        return
    known = set(days)
    if len(rows) < 800 or len({(t["ex"], t["code"], t["period"]) for t in rows}) != len(rows):
        raise ValueError(f"{key} 分配记录重复或缺失过多")
    for t in rows:
        if (not t["ex"].startswith(key) or t["ex"] not in known
                or any(not isfinite(t[k]) or t[k] < 0 for k in ("cash", "shares"))):
            raise ValueError(f"{key} 分配日期或金额无效")


def read(root, kind, key, days):
    file = path(root, kind, key)
    if file.is_symlink() or not file.is_file() or file.stat().st_size > 8 * 1024**2:
        raise ValueError(f"缺少早期分配和参照 {key}")
    item = sealed.read(file, identity(kind, key))
    validate(kind, key, item["result"], days)
    return item


def load(root, days):
    data, evidence = {}, []
    for kind, key in required():
        item = read(root, kind, key, days)
        data[kind, key] = item["result"]
        evidence.append(dict(kind=kind, key=key, digest=item["digest"], count=len(item["result"])))
    return data, evidence


async def fetch(http, kind, key):
    if kind == "actions":
        return await distributions(http, date(int(key), 1, 1), date(int(key), 12, 31))
    provider = TencentDailyBarProvider(http=http)
    symbol = StockSymbol(code=key, market="SH")
    result = {}
    first = spec.FIRST if key == "000300" else spec.SPANS["past"][0]
    for year in ([2011, 2013, 2015, 2017] if key == "000300" else [2014, 2016, 2017]):
        part = await provider.historical_closes(symbol, date(year, 12, 31), 590)
        for day, price in part.items():
            if day in result and result[day] != price:
                raise ValueError("旧基金或指数跨页不一致")
            if day >= first:
                result[day] = price
    return result


async def collect(root):
    days = sessions(root)
    http = ProviderHttpClient(timeout_seconds=20, minimum_interval_seconds=.65)
    try:
        for kind, key in required():
            target = path(root, kind, key)
            if target.exists() or target.is_symlink():
                read(root, kind, key, days)
                continue
            for attempt in range(3):
                try:
                    rows = await fetch(http, kind, key)
                    break
                except ProviderError as exc:
                    if not exc.retryable or attempt == 2:
                        raise
                    await asyncio.sleep(4 << attempt)
            validate(kind, key, rows, days)
            sealed.publish(target, identity(kind, key), datetime.now(archive.ZONE), rows)
            LOG.info("已核对 %s %s %d 条", kind, key, len(rows))
    finally:
        await http.aclose()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="核验 2010 至 2017 年历史分配与基准")
    cli.add_argument("--root", type=Path, default=Path("data"))
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(collect(cli.parse_args().root))
