"""Convert the pinned daily archive once. Replay and the web service do not require DuckDB."""
import argparse
from collections import Counter
from datetime import datetime
import gzip
from hashlib import file_digest
import io
from pathlib import Path
import re

import numpy as np

from ..paper import cross_experiment_archive as sealed
from . import archive, early_protocol as spec, market

REVISION = "7943d4c4460117f7e6e933384e286b5e52c88afa"
FILES = {
    "daily": "142e60895eb54d3788251199beec0e7dbbea3673650c42760587d0f0a677bf72",
    "valuation": "1b4ac2652d58700eb3ead49218ee0df805fbb674ad8d9e1df4dd88429b0b9270",
    "stock_basic": "0c1616ba32b4a2a4a358c85cd6ad68f3c87b94eea19e92e0ee56c5a1a1fbebc2",
    "adj_factor": "021a6c8ae9f044881f8ff0f70bad4a3f6464f23d04fc3df7aadae55963ef08b8",
    "trade_calendar": "8d1a2869c3ae41ee6b690794c267dd7e7e55bdf688052530a6b4a72290d05a06",
}
# Fixed-width values, no executable objects or pickle. No use of the present company name.
BAR = np.dtype([(k, market._BAR[k]) for k in market._BAR.names if k != "name"])
FOLDER = "prices-v1"


def local_files(root):
    files = {}
    for key, expected in FILES.items():
        path = spec.folder(root) / "parquet" / (key + ".parquet")
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"缺少固定版本的历史原始文件 {key}")
        with path.open("rb") as raw:
            if file_digest(raw, "sha256").hexdigest() != expected:
                raise ValueError(f"历史原始文件摘要不符 {key}")
        files[key] = str(path)
    return files


def sections(files, *, first=spec.FIRST, last=spec.LAST):
    import duckdb

    with duckdb.connect(config={"threads": 2, "memory_limit": "1200MB", "allow_unsigned_extensions": False}) as con:
        for key, path in files.items():
            con.read_parquet(path).create_view(key)
        calendar = [str(r[0]) for r in con.sql("""
            SELECT date::DATE FROM trade_calendar WHERE is_trading_day AND date < '2022-01-01' ORDER BY date
        """).fetchall()]
        if calendar != [d for d in spec.sessions() if d >= "2020"]:
            raise ValueError("行情包提供的 2020 至 2021 交易日与交易所不符")
        # No name, current membership, latest sector or post-period fundamentals enter this join.
        data = con.sql("""
            SELECT stock_code::INTEGER AS code, d.date::DATE AS day, d.open AS opening, d.close AS close,
                   coalesce(d.volume, 0)::BIGINT AS volume, coalesce(d.amount, 0) AS amount,
                   CASE WHEN v.is_st IS NULL THEN -1 ELSE v.is_st::INTEGER END AS risk
            FROM daily d LEFT JOIN valuation v USING(stock_code, date)
            WHERE d.date BETWEEN ? AND ?
            ORDER BY stock_code, d.date
        """, params=[first, last]).fetchnumpy()
        factors = con.sql("""
            SELECT stock_code::INTEGER AS code, ex_date::DATE AS day, back_factor
            FROM adj_factor WHERE ex_date <= ? ORDER BY stock_code, ex_date
        """, params=[last]).fetchnumpy()
        exits = dict(con.sql("""
            SELECT stock_code, out_date FROM stock_basic
            WHERE out_date BETWEEN ? AND ?
        """, params=[str(first), str(last)]).fetchall())
    return data, factors, exits


def index(values):
    # Sorting by code then observed date makes the factor lookup strictly backward.
    days = values["day"].astype("datetime64[D]").astype("int64")
    return values["code"].astype("int64") * 100_000 + days


def references(data, factors):
    keys, ex = index(data), index(factors)
    values = factors["back_factor"]
    if (len(ex) == 0 or not (np.diff(ex) > 0).all() or not (np.diff(keys) > 0).all()
            or not (np.isfinite(values) & (values > 0)).all()):
        raise ValueError("证券日或除权因子重复、非递增或不可用")
    offsets = np.searchsorted(ex, keys, side="right") - 1
    ready = (offsets >= 0) & (factors["code"][offsets] == data["code"])
    factors_at_close = np.where(ready, values[offsets], 1.)
    pair = data["code"][1:] == data["code"][:-1]
    factor_changed = pair & (factors_at_close[1:] != factors_at_close[:-1])
    raw = np.round(data["close"][:-1], 2) * factors_at_close[:-1] / factors_at_close[1:]
    prior = np.where(pair, np.floor(raw * 100 + .50000001) / 100, 0.)
    return np.r_[0., prior], np.r_[False, factor_changed], int((~ready).sum())


def panel(data, factors, exits, days):
    codes, column = np.unique(data["code"], return_inverse=True)
    labels = [f"{int(c):06d}" for c in codes]
    observed, row = np.unique(data["day"].astype("datetime64[D]"), return_inverse=True)
    if list(map(str, observed)) != days or not all(re.fullmatch(r"[036]\d{5}", c) for c in labels):
        raise ValueError("历史行情日期或证券范围错误")
    for key in ("opening", "close", "volume", "amount"):
        values = data[key]
        if not np.isfinite(values).all() or (values < 0).any():
            raise ValueError(f"行情字段无效 {key}")
    if (data["close"] <= 0).any() or not np.isin(data["risk"], [-1, 0, 1]).all():
        raise ValueError("历史收盘或风险标记无效")
    bars = np.zeros((len(days), len(codes)), dtype=BAR)
    ref, ex, unavailable = references(data, factors)
    bars["previous"][row, column] = ref
    bars["ex"][row, column] = ex
    bars["risk"][row, column] = data["risk"] != 0
    traded = (data["volume"] > 0) & (data["amount"] > 0) & (data["opening"] > 0)
    bars["opening"][row, column] = np.where(traded, np.round(data["opening"], 2), 0.)
    bars["close"][row, column] = np.round(data["close"], 2)
    bars["volume"][row, column] = np.where(traded, data["volume"], 0)
    bars["amount"][row, column] = np.where(traded, data["amount"], 0.)
    for j, code in enumerate(labels):
        if code in exits:
            left = int(np.searchsorted(observed, np.datetime64(exits[code])))
            if (bars["close"][left:, j] > 0).any():
                raise ValueError(f"{code} 退出后仍有当日行情")
            bars["exit"][left:, j] = True
    metrics = dict(quoted=len(row), traded=int(traded.sum()), unknownRisk=int((data["risk"] < 0).sum()),
                   noPriorFactor=unavailable, missingExits=sorted(set(exits) - set(labels)),
                   exits=len(set(exits) & set(labels)), minActive=int(np.bincount(row[traded], minlength=len(days)).min()))
    return labels, bars, metrics


def overlap(root, codes, bars, days, *, aliases=None, omissions=None):
    """Check the other supplier's raw market data. These prices never patch the early book."""
    locations = {c: i for i, c in enumerate(codes)}
    counts, evidence = Counter(), {}
    worst = 1.
    for i, day in enumerate(days):
        if day < "2021-09-01":
            continue
        raw = archive.read_package(root / archive.FOLDER / "batches" / (day.replace("-", "") + ".zip"))
        evidence[day] = archive.fingerprint(raw)
        stocks, quotes, _, _ = market.decode(raw, day)
        if aliases:
            stocks = [aliases.get(code, code) for code in stocks]
            if len(stocks) != len(set(stocks)):
                raise ValueError("同一证券两个代码同时存在")
        available = [j for j, code in enumerate(stocks) if quotes["volume"][j] > 0 and quotes["opening"][j] > 0]
        common = [j for j in available if stocks[j] in locations and bars["volume"][i, locations[stocks[j]]] > 0]
        if omissions is not None:
            omissions.update(stocks[j] for j in set(available) - set(common))
        if not common:
            raise ValueError("行情比对没有共同股票")
        other = bars[i, [locations[stocks[j]] for j in common]]
        benchmark = quotes[common]
        worst = min(worst, len(common)/len(available))
        counts.update(sessions=1, traded=len(available), shared=len(common),
                      otherOnly=int((bars["volume"][i] > 0).sum()) - len(common))
        for field in ("opening", "close", "previous"):
            counts[field] += int((abs(other[field] - benchmark[field]) > .005001).sum())
        counts["risk"] += int((other["risk"] != benchmark["risk"]).sum())
    return dict(**counts, minimum=worst, digest=sealed.digest(evidence))


def material(root):
    return spec.folder(root) / FOLDER


def identity():
    return dict(version=FOLDER, revision=REVISION, files=FILES, calendar=sealed.digest(spec.sessions()))


def check(codes, metrics, cross):
    if (len(codes) < 4000 or metrics["minActive"] < 2500 or cross["sessions"] != 81
            or cross["minimum"] < .95 or max(cross["opening"], cross["close"]) > cross["shared"] * .01):
        raise ValueError("更早日线与通达信的可交易覆盖或原价差异过大")


def prepare(root, *, check_only=False):
    days = spec.sessions()
    files = local_files(root)
    codes, bars, metrics = panel(*sections(files), days)
    cross = overlap(root, codes, bars, days)
    print(metrics, cross)
    check(codes, metrics, cross)
    packed = gzip.compress(bars.tobytes(), compresslevel=3, mtime=0)
    content = dict(codes=codes, metrics=metrics, overlap=cross, proof=archive.fingerprint(packed))
    if check_only:
        previous, _ = load(root)
        if previous["result"] != content:
            raise ValueError("历史原价重算与初算不一致")
    else:
        archive.publish(material(root) / (content["proof"] + ".bin.gz"), packed)
        sealed.publish(material(root) / "report.json", identity(), datetime.now(archive.ZONE), content)


def read_metadata(directory, expected):
    path = directory / "report.json"
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 256 * 1024:
        raise ValueError("缺少早期行情摘要")
    item = sealed.read(path, expected)
    row = item["result"]
    codes = row["codes"]
    check(codes, row["metrics"], row["overlap"])
    if (len(codes) > 8000 or codes != sorted(set(codes)) or any(not re.fullmatch(r"[036]\d{5}", c) for c in codes)
            or not re.fullmatch(r"[a-f0-9]{64}", row["proof"])):
        raise ValueError("早期价格标识或代码有误")
    return item


def metadata(root):
    return read_metadata(material(root), identity())


def load(root):
    return load_bars(material(root), metadata(root))


def load_bars(directory, item, *, sessions=None):
    row = item["result"]
    digest = row["proof"]
    path = directory / (digest + ".bin.gz")
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 160 * 1024**2:
        raise ValueError("早期日线文件无效")
    raw = path.read_bytes()
    if archive.fingerprint(raw) != digest:
        raise ValueError("早期日线文件已变化")
    shape = (len(spec.sessions()) if sessions is None else sessions, len(row["codes"]))
    limit = shape[0] * shape[1] * BAR.itemsize
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
        binary = stream.read(limit + 1)
    if len(binary) != limit:
        raise ValueError("早期日线长度不符")
    return item, np.frombuffer(binary, dtype=BAR).reshape(shape)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="核验四年历史原价和重叠区间，生成独立行情文件")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    prepare(args.root, check_only=args.verify)
