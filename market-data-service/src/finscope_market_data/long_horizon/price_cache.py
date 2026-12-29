"""Explicit local build. Replays still verify every source package before using the matrix."""
import argparse
from datetime import datetime
import inspect
from pathlib import Path
from time import perf_counter

import numpy as np

from ..forecast import calendar_update
from ..paper import cross_experiment_archive as sealed
from ..providers.tdx_package import TdxDailyPackageService, TdxDailyRecord
from . import archive, market, protocol

VERSION = "daily-matrix-v1"


def identity(days):
    methods = (market.decode, market.decode_prices, TdxDailyPackageService.parse_research_session,
               TdxDailyPackageService._parse, TdxDailyRecord.is_stock_code, TdxDailyRecord.is_a_share.fget)
    layout = [market._BAR.descr, market._INDEX, market._ETF, *map(inspect.getsource, methods)]
    return dict(version=VERSION, calendar=sealed.digest(days), decoder=sealed.digest(layout))


def paths(root, days):
    folder = root / archive.FOLDER / VERSION
    key = identity(days)
    return folder / (sealed.digest(key) + ".json"), key


def read(root, days):
    if not (root / archive.FOLDER / VERSION).is_dir():
        return None
    path, key = paths(root, days)
    if not path.exists() and not path.is_symlink():
        return None
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024**2:
        raise ValueError("日线矩阵目录文件无效")
    data = sealed.read(path, key)["result"]
    codes = tuple(data["codes"])
    index, passive = (np.asarray(data[k], dtype=float) for k in ("index", "passive"))
    if (not codes or sorted(set(codes)) != list(codes) or set(data["packages"]) != set(days)
            or any(v.shape != (len(days),) or not np.isfinite(v).all() or v.min() <= 0 for v in (index, passive))):
        raise ValueError("日线矩阵证券、日期或基准不符")
    body = path.with_suffix(".bin")
    shape = len(days), len(codes)
    if body.is_symlink() or not body.is_file() or body.stat().st_size != shape[0] * shape[1] * market._BAR.itemsize:
        raise ValueError("日线矩阵文件不完整")
    bars = np.memmap(body, dtype=market._BAR, mode="r", shape=shape)
    if archive.fingerprint(bars) != data["proof"]:
        raise ValueError("日线矩阵内容校验失败")
    for day in days:
        raw = archive.read_package(root / archive.FOLDER / "batches" / (day.replace("-", "") + ".zip"))
        if archive.fingerprint(raw) != data["packages"][day]:
            raise ValueError(f"{day} 原始盘后包与日线矩阵不一致")
    return codes, bars, index, passive, data["packages"]


def build(root, days, *, verify=False):
    start = perf_counter()
    codes, bars, index, passive, packages = market.decode_prices(root, days)
    meta = dict(codes=list(codes), index=index.tolist(), passive=passive.tolist(), packages=packages,
                proof=archive.fingerprint(bars))
    decoded = perf_counter() - start
    if not verify:
        path, key = paths(root, days)
        archive.publish(path.with_suffix(".bin"), memoryview(bars).cast("B"))
        sealed.publish(path, key, datetime.now(archive.ZONE), meta)
    start = perf_counter()
    cached = read(root, days)
    checked = perf_counter() - start
    if (cached is None or cached[0] != codes or cached[4] != packages or not np.array_equal(cached[2], index)
            or not np.array_equal(cached[3], passive) or archive.fingerprint(cached[1]) != meta["proof"]):
        raise ValueError("日线矩阵和逐包解码不一致")
    print(f"{len(days)} 日 × {len(codes)} 只，原始解码 {decoded:.3f}s，校验读取 {checked:.3f}s，{meta['proof']}")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="离线生成并逐包核对固定日期的日线矩阵")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    calendar_update.restore(args.root)
    build(args.root, tuple(protocol.dates()), verify=args.verify)
