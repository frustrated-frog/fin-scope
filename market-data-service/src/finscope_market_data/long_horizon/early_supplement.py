"""Decode only the pinned archive's raw daily series. No financials, pickle or file extraction."""
from collections import Counter, defaultdict
from hashlib import file_digest
import re
from zipfile import ZipFile

import numpy as np

from . import early_protocol as spec

REVISION = "ee0fa6b2299cb5e927d2df491888c84f6c9c027a"
SHA256 = "50d6fbb35634eb858f0e665e4811cbcbdcaccfba1d1e0084e8b7227deae17757"


def verified_file(root):
    path = spec.folder(root) / "parquet" / "cn_data.zip"
    if path.is_symlink() or not path.is_file() or path.stat().st_size != 883089271:
        raise ValueError("缺少补充行情压缩包或长度不符")
    with path.open("rb") as raw:
        if file_digest(raw, "sha256").hexdigest() != SHA256:
            raise ValueError("补充行情摘要不符")
    return path


def read(package, key, limit):
    info = package.getinfo("cn_data/" + key)
    if info.file_size > limit:
        raise ValueError("补充行情分区长度异常")
    return package.read(info)


def column(package, symbol, name, offset, length, total):
    raw = read(package, f"features/{symbol}/{name}.day.bin", 4 * (total + 1))
    values = np.frombuffer(raw, dtype="<f4")
    if (len(values) < 2 or not float(values[0]).is_integer() or values[0] < 0
            or int(values[0]) + len(values) - 1 > total):
        raise ValueError(f"{symbol} 历史字段起点或长度错误")
    first = int(values[0]) - offset
    start, stop = max(0, first), min(length, first + len(values) - 1)
    output = np.full(length, np.nan)
    if start < stop:
        output[start:stop] = values[1 + start - first:1 + stop - first]
    return output


def instruments(package, category, days):
    rows = defaultdict(list)
    for line in read(package, f"instruments/{category}.txt", 250_000).decode().splitlines():
        symbol, first, end = line.split()
        if not re.fullmatch(r"([03]\d{5}\.SZ|6\d{5}\.SH)", symbol) or end < first:
            raise ValueError("补充证券代码或时间无效")
        if first <= days[-1] and end >= days[0]:
            rows[symbol].append((first, end))
    return rows


def additions(package, days, codes, bars, *, require_missing=True):
    calendar = read(package, "calendars/day.txt", 100_000).decode().splitlines()
    offset = calendar.index(days[0])
    if calendar[offset:offset + len(days)] != days:
        raise ValueError("补充行情日历与交易所不符")
    positions = {code: j for j, code in enumerate(codes)}
    risk = instruments(package, "st", days)
    observed = np.array(days)
    output = defaultdict(list)
    counts, changes = Counter(), Counter()
    blank = np.zeros(len(days), dtype=bars.dtype)
    files = set(package.namelist())
    for symbol in instruments(package, "all", days):
        code = symbol[:6]
        if code not in positions and f"cn_data/features/{symbol}/open.day.bin" not in files:
            counts["unquoted"] += 1
            continue
        primary = bars[:, positions[code]] if code in positions else blank
        opening, close, volume, vwap = (column(package, symbol, k, offset, len(days), len(calendar))
                                        for k in ("open", "close", "volume", "vwap"))
        active = (np.isfinite(opening + close + volume + vwap) & (opening > 0) & (close > 0)
                  & (volume > 0) & (vwap > 0))
        flags = np.zeros(len(days), dtype=bool)
        for first, last in risk.get(symbol, ()):
            flags |= (observed >= first) & (observed <= last)
        common = active & (primary["volume"] > 0)
        missing = active & (primary["close"] <= 0) & ~primary["exit"]
        counts.update(shared=int(common.sum()),
                      opening=int((common & (abs(opening - primary["opening"]) > .005001)).sum()),
                      close=int((common & (abs(close - primary["close"]) > .005001)).sum()),
                      risk=int((common & (flags != primary["risk"])).sum()),
                      protected=int((active & ~common & ~missing).sum()))
        if not missing.any():
            continue
        take = np.flatnonzero(missing)
        changes[code] = len(take)
        shares = np.rint(volume[take] * 100).astype(np.int64)
        if (shares <= 0).any():
            raise ValueError("补充行情成交股数无效")
        output["code"].append(np.full(len(take), int(code)))
        output["day"].append(observed[take].astype("datetime64[D]"))
        output["opening"].append(opening[take])
        output["close"].append(close[take])
        output["volume"].append(shares)
        output["amount"].append(vwap[take] * shares)
        output["risk"].append(flags[take].astype(int))
        for name in ("up_limit", "down_limit"):
            output[name].append(column(package, symbol, name, offset, len(days), len(calendar))[take])
    if require_missing and not changes:
        raise ValueError("查无符合要求的历史补充交易")
    count = sum(changes.values())
    audit = dict(**counts, days=count, codes=len(changes), members=dict(changes))
    return {k: np.concatenate(v) for k, v in output.items()}, audit


def supplement(root, days, codes, bars):
    with ZipFile(verified_file(root)) as package:
        return additions(package, days, codes, bars)
