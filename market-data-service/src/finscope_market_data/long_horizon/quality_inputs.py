"""Dated inputs for the frozen growth comparison. Only this command uses the network."""
import argparse
import asyncio
from datetime import date, datetime
import logging
from math import isfinite
from pathlib import Path

from ..forecast import calendar_update
from ..paper import cross_experiment_archive as sealed
from ..providers.base import ProviderError
from ..providers.http import ProviderHttpClient
from ..providers.research_history import quality_partition
from . import archive, protocol

VERSION = "quality-inputs-v1"
LOG = logging.getLogger(__name__)
# Month-end valuation warm-up only. No simulated orders or calendar changes before 2021-09.
PREHISTORY = ("2020-10-30", "2020-11-30", "2020-12-31", "2021-01-29", "2021-02-26",
              "2021-03-31", "2021-04-30", "2021-05-31", "2021-06-30", "2021-07-30", "2021-08-31")


def periods(signal):
    """Current YTD, prior FY, prior YTD, second prior FY, second prior YTD."""
    day = date.fromisoformat(signal)
    year = day.year - (2 if day.month <= 4 else 1)
    suffix = "03-31" if 5 <= day.month <= 8 else "06-30" if 9 <= day.month <= 10 else "09-30"
    return (f"{year}-{suffix}", f"{year-1}-12-31", f"{year-1}-{suffix}", f"{year-2}-12-31",
            f"{year-2}-{suffix}")


def snapshot_dates(days):
    ends = [*PREHISTORY, *(d for d, after in zip(days, days[1:]) if d[:7] != after[:7])]
    result = {}
    for signal in protocol.signals(days):
        i = ends.index(signal)
        if i < 14:
            raise ValueError("估算通道不足十四个月预热")
        dates = tuple(ends[i - n] for n in (1, 13, 2, 14))
        for n, earlier in zip((1, 13, 2, 14), dates, strict=True):
            a, b = date.fromisoformat(signal), date.fromisoformat(earlier)
            if 12 * (a.year - b.year) + a.month - b.month != n:
                raise ValueError("估算通道存在跨月缺口")
        result[signal] = dates
    return result


def needed(days):
    requirements = set()
    for signal, months in snapshot_dates(days).items():
        filings = periods(signal)
        requirements.update(("income", d) for d in filings)
        requirements.update(("cash", d) for d in filings[:3])
        requirements.update(("ratios", d) for d in months)
    return sorted(requirements)


def location(root, kind, day):
    return root / archive.FOLDER / VERSION / kind / (day + ".json")


def validate(rows, kind):
    if kind not in ("income", "cash", "ratios"):
        raise ValueError("未知质量成长数据类型")
    size = 5 if kind == "income" else 4
    if not isinstance(rows, dict) or not rows:
        raise ValueError("质量成长截面为空")
    for code, row in rows.items():
        if (not isinstance(code, str) or len(code) != 6 or not code.isdigit() or not code.startswith(("0", "3", "6"))
                or not isinstance(row, list) or len(row) != size):
            raise ValueError("质量成长证券或字段不匹配")
        if kind != "ratios":
            for stamp in row[:2]:
                if stamp is not None and (not isinstance(stamp, str) or str(date.fromisoformat(stamp)) != stamp):
                    raise ValueError("财报日期无效")
            if row[2] is not None and not isinstance(row[2], str):
                raise ValueError("财报类别无效")
        for value in row[3:] if kind != "ratios" else row:
            if value is not None and (type(value) not in (float, int) or not isfinite(value)):
                raise ValueError("质量成长金额无效")


def read(root, kind, day):
    path = location(root, kind, day)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 4 * 1024**2:
        raise ValueError(f"缺少有效质量成长截面 {kind} {day}")
    saved = sealed.read(path, dict(version=VERSION, kind=kind, day=day))
    validate(saved["result"], kind)
    return saved


def load(root, days):
    data, sources = {}, []
    for kind, day in needed(days):
        part = read(root, kind, day)
        data[kind, day] = part["result"]
        file_digest = archive.fingerprint(location(root, kind, day).read_bytes())
        sources.append(dict(kind=kind, day=day, digest=part["digest"], fileDigest=file_digest, count=len(part["result"]),
                            collected=part["createdAt"]))
    return data, sources


async def collect_one(root, http, kind, day):
    path = location(root, kind, day)
    if path.exists() or path.is_symlink():
        read(root, kind, day)
        return
    for attempt in range(3):
        try:
            rows = await quality_partition(http, kind, date.fromisoformat(day))
            break
        except ProviderError as error:
            if not error.retryable or attempt == 2:
                raise
            await asyncio.sleep(4 << attempt)
    validate(rows, kind)
    sealed.publish(path, dict(version=VERSION, kind=kind, day=day), datetime.now(archive.ZONE), rows)
    LOG.info("已核对 %s %s 共 %d 条", kind, day, len(rows))


async def collect(root):
    calendar_update.restore(root)
    work = needed(protocol.dates())
    http = ProviderHttpClient(timeout_seconds=20, minimum_interval_seconds=.55)
    try:
        for kind, day in work:
            await collect_one(root, http, kind, day)
    finally:
        await http.aclose()
    LOG.info("已归档 %d 个截面", len(work))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="单独补齐质量成长研究的历史合并报表与月末估值")
    parser.add_argument("--root", type=Path, default=Path("data"))
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(collect(parser.parse_args().root))
