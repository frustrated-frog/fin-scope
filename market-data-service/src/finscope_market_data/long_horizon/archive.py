"""Explicit, bounded imports to an independent cache. A replay never downloads or repairs data."""
import argparse
import asyncio
from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import date, datetime
from hashlib import file_digest, sha256
import json
import logging
import os
from pathlib import Path
import sqlite3
from stat import S_ISREG
from tempfile import NamedTemporaryFile
import time

from ..forecast import calendar_update
from ..providers.http import ProviderHttpClient
from ..providers.research_distributions import distributions
from ..providers.research_history import partition
from ..providers.tdx_package import TdxDailyPackageService
from ..research_archive import DB_NAME, SCHEMA, ZONE, save
from .protocol import END, dates, signals

LOG = logging.getLogger(__name__)
FOLDER = "long-horizon"
_READ_HASHES = ContextVar("horizon_read_hashes", default=None)


@contextmanager
def verified_files():
    """Share digests only between the original and revised proof checks of one synchronous read."""
    token = _READ_HASHES.set({})
    try:
        yield
    finally:
        _READ_HASHES.reset(token)


def _stamp(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def file_proof(path, limit_mb):
    try:
        stat = path.lstat()
    except FileNotFoundError:
        raise ValueError("研究资料缺失") from None
    if not S_ISREG(stat.st_mode) or stat.st_size > limit_mb * 1024**2:
        raise ValueError("研究资料类型或大小异常")
    cache = _READ_HASHES.get()
    stamp = _stamp(stat)
    key = (path, stamp)
    if cache is not None and key in cache:
        return cache[key]
    with path.open("rb") as stream:
        if _stamp(os.fstat(stream.fileno())) != stamp:
            raise ValueError("读取期间研究资料发生变化")
        digest = file_digest(stream, "sha256").hexdigest()
        if _stamp(path.lstat()) != stamp:
            raise ValueError("读取期间研究资料发生变化")
    if cache is not None:
        cache[key] = digest
    return digest


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode()


def fingerprint(content):
    return sha256(content).hexdigest()


def publish(path, content):
    """A complete new file or an identical concurrent copy, never a replacement."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
            try:
                os.link(temp, path)
            except FileExistsError:
                if path.is_symlink() or path.read_bytes() != content:
                    raise ValueError(f"已有不同内容，拒绝覆盖 {path.name}") from None
        finally:
            temp.unlink(missing_ok=True)


def read_package(path):
    if (path.is_symlink() or not path.is_file()
            or not 0 < path.stat().st_size <= TdxDailyPackageService.max_download_bytes):
        raise ValueError(f"缺少有效盘后包 {path.name}")
    return path.read_bytes()


def package_locations(root, name):
    """Prefer sealed history, then the original paper cache. Compare alternate TDX copies on import."""
    found = []
    for pool in (root / FOLDER / "batches", root / "paper-cross-daily-packages",
                 root / "tdx-daily-packages", root / "alpha-equity-packages"):
        path = pool / name
        if pool.is_symlink() or path.is_symlink():
            raise ValueError(f"禁止链接到外部行情 {name}")
        if not path.exists():
            continue
        if not path.is_file() or not 0 < path.stat().st_size <= TdxDailyPackageService.max_download_bytes:
            raise ValueError(f"缺少有效盘后包 {name}")
        if pool == root / FOLDER / "batches":
            return "archived", (path,)
        if pool.name == "paper-cross-daily-packages":
            return "cached", (path,)
        found.append(path)
    return ("cached" if found else "missing"), tuple(found)


def quotes(root, days, source):
    for day in days:
        name = day.replace("-", "") + ".zip"
        destination = root / FOLDER / "batches" / name
        state, paths = package_locations(root, name)
        if state == "archived":
            continue
        when = date.fromisoformat(day)
        if paths:
            content = read_package(paths[0])
            if any(read_package(path) != content for path in paths[1:]):
                raise ValueError(f"本地盘后包副本不一致 {name}")
        elif source is None:
            raise ValueError(f"仅复用本地文件，缺少盘后包 {name}")
        else:
            content = source.download(when)
            time.sleep(.6)
        # Do not run fetch() on a rolling paper-trading cache or prune an archived date.
        TdxDailyPackageService.parse_research_session(content, when)
        publish(destination, content)
        LOG.info("盘后行情已归档 %s", day)


def action_file(root, start, end):
    return root / FOLDER / "distributions" / f"{start}_{end}.json"


def years(end):
    for year in range(2022, end.year + 1):
        yield date(year, 1, 1), min(end, date(year, 12, 31))


async def notices(root, http, through):
    for start, end in years(through):
        path = action_file(root, start, end)
        if path.exists():
            read_notices(path, start, end)
            continue
        items = await distributions(http, start, end)
        publish(path, canonical(dict(start=str(start), end=str(end), rows=items,
                                     digest=fingerprint(canonical(items)))))
        LOG.info("公司分配已归档 %s 至 %s 共 %d 条", start, end, len(items))


def read_notices(path, start, end):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 32 * 1024**2:
        raise ValueError(f"缺少有效公司分配文件 {path.name}")
    data = json.loads(path.read_bytes())
    if (data["start"] != str(start) or data["end"] != str(end) or not data["rows"]
            or fingerprint(canonical(data["rows"])) != data["digest"]):
        raise ValueError(f"公司分配校验未通过 {path.name}")
    return data


def valuation_rows(path, day):
    if not path.is_file() or path.is_symlink():
        return None
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        result = db.execute("SELECT n,fetched FROM partition_log WHERE kind='valuation' AND day=?", (day,)).fetchone()
        if not result:
            return None
        rows = db.execute("SELECT code,name,cap,pe,pb FROM valuation WHERE day=? ORDER BY code", (day,)).fetchall()
    if not rows or len(rows) != result[0]:
        raise ValueError(f"{day} 估值分区不完整")
    return rows, result[1]


async def valuations(root, http, days):
    destination = root / FOLDER / DB_NAME
    if destination.is_symlink():
        raise ValueError("拒绝写入链接数据库")
    with closing(sqlite3.connect(destination)) as db:
        db.executescript(SCHEMA)
    for day in signals(days):
        if valuation_rows(destination, day):
            continue
        local = valuation_rows(root / DB_NAME, day)
        if local:
            rows, fetched = local
        else:
            rows = await partition(http, "valuation", date.fromisoformat(day))
            fetched = datetime.now(ZONE).replace(tzinfo=None).isoformat()
        save(destination, "valuation", day, rows, fetched)
        LOG.info("月末估值已归档 %s 共 %d 条", day, len(rows))


async def collect(root, through, part):
    calendar_update.restore(root)
    calendar = dates(through)
    (root / FOLDER).mkdir(parents=True, exist_ok=True)
    if part in ("all", "notices", "valuations"):
        http = ProviderHttpClient(timeout_seconds=16, minimum_interval_seconds=.55)
        try:
            if part != "valuations":
                await notices(root, http, through)
            if part != "notices":
                await valuations(root, http, calendar)
        finally:
            await http.aclose()
    if part in ("all", "quotes"):
        source = TdxDailyPackageService(root / FOLDER / "batches", a_shares_only=True)
        quotes(root, calendar, source)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="准备长周期研究资料，按缺失分区续传，不覆盖已归档日")
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--through", type=date.fromisoformat, default=END)
    parser.add_argument("--part", choices=("quotes", "valuations", "notices", "all"), default="all")
    options = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(collect(options.root, options.through, options.part))
