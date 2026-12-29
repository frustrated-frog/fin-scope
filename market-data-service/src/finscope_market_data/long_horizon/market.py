"""As-of price tape. The union of identifiers is an array index, never a universe filter."""
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from datetime import date
from math import isclose, isfinite

import numpy as np

from ..forecast import calendar_update
from ..providers.tdx_package import TdxDailyPackageService
from ..research_archive import MIN_RECENT_VALUES
from . import archive
from .protocol import dates, signals

_BAR = np.dtype([("previous", "<f8"), ("opening", "<f8"), ("close", "<f8"), ("volume", "<i8"),
                 ("amount", "<f8"), ("risk", "?"), ("exit", "?"), ("ex", "?"), ("name", "S32")])
_INDEX, _ETF = "000300", "510300"


@dataclass(frozen=True)
class StockExchange:
    """A suspended share converted to a listed share, with a separately modelled remainder."""
    source: str
    target: str
    record: str
    notice: str
    listing: str
    numerator: int
    denominator: int
    extra: bool

    @property
    def code(self):
        """The frozen ledger indexes the source quote before delivering the new shares."""
        return self.source

    def __post_init__(self):
        if (self.source == self.target or not self.record < self.listing or self.notice >= self.listing
                or any(type(n) is not int or n <= 0 for n in (self.numerator, self.denominator))
                or type(self.extra) is not bool):
            raise ValueError("换股代码、登记日、公告日、上市日或比例不符")


@dataclass(frozen=True)
class Tape:
    days: tuple[str, ...]
    codes: tuple[str, ...]
    bars: np.ndarray
    index: np.ndarray
    passive: np.ndarray
    actions: dict
    valuations: dict
    sources: dict
    exchanges: tuple[StockExchange, ...] = ()

    def coverage(self):
        present = self.bars["close"] > 0
        counts = present.sum(axis=1)
        missing, all_rows = [], 0
        for day, values in self.valuations.items():
            row = present[self.days.index(day)]
            absent = [i for i in np.flatnonzero(row) if self.codes[i] not in values]
            missing.append(dict(day=day, listed=int(row.sum()), missing=len(absent),
                                absentAtEnd=sum(not present[-1, i] for i in absent)))
            all_rows += len(values)
        return dict(first=self.days[0], last=self.days[-1], sessions=len(self.days), codes=len(self.codes),
                    minListed=int(counts.min()), maxListed=int(counts.max()), stockDays=int(counts.sum()),
                    absentAtEnd=int((~present[-1]).sum()), valuationRows=all_rows, valuationCoverage=missing,
                    distributions=sum(map(len, self.actions.values())),
                    inputDigest=archive.fingerprint(archive.canonical(self.sources)))


def decode(content, day):
    records = TdxDailyPackageService.parse_research_session(content, date.fromisoformat(day))
    references = {r.symbol.code: r for r in records if r.symbol.market.value == "SH" and not r.is_a_share}
    stocks = [r for r in records if r.symbol.market.value in ("SH", "SZ") and r.is_a_share]
    counts = Counter(r.symbol.market.value for r in stocks)
    if counts["SH"] < 1500 or counts["SZ"] < 2000:
        raise ValueError(f"{day} 沪深行情截面不完整")
    if (set(references) != {_INDEX, _ETF}
            or any(r.close <= 0 or r.previous_close <= 0 or not r.volume for r in references.values())):
        raise ValueError(f"{day} 缺少基准行情")
    codes = [r.symbol.code for r in stocks]
    if len(set(codes)) != len(codes):
        raise ValueError(f"{day} 股票代码重复")
    quotes = np.array([(r.previous_close, r.open, r.close, r.volume, r.amount, "ST" in r.name.upper(),
                        "退" in r.name, r.name.startswith(("XD", "XR", "DR")), r.name.encode("gbk"))
                       for r in stocks], dtype=_BAR)
    return codes, quotes, references[_INDEX], references[_ETF]


def prices(root, days):
    from . import price_cache

    cached = price_cache.read(root, days)
    return cached if cached is not None else decode_prices(root, days)


def decode_prices(root, days):
    hashes, chunks, benchmark, passive = {}, deque(), [], []
    identifiers = {}
    for day in days:
        raw = archive.read_package(root / archive.FOLDER / "batches" / (day.replace("-", "") + ".zip"))
        hashes[day] = archive.fingerprint(raw)
        codes, quotes, index, fund = decode(raw, day)
        if benchmark and not isclose(index.previous_close, benchmark[-1], abs_tol=.01):
            raise ValueError(f"{day} 沪深300行情不连续")
        if chunks and len(codes) < .97 * len(chunks[-1][0]):
            raise ValueError(f"{day} 沪深覆盖异常下降")
        # Keep a single string per security instead of one per security-day.
        ids = np.fromiter((identifiers.setdefault(c, len(identifiers)) for c in codes),
                          dtype=np.int32, count=len(codes))
        chunks.append((ids, quotes))
        benchmark.append(index.close)
        passive.append((passive[-1] * fund.close / fund.previous_close) if passive else fund.close)
    keys = tuple(sorted(identifiers))
    column = np.empty(len(keys), dtype=np.int32)
    for i, code in enumerate(keys):
        column[identifiers[code]] = i
    bars = np.zeros((len(days), len(keys)), dtype=_BAR)
    for i in range(len(days)):
        ids, quotes = chunks.popleft()
        bars[i, column[ids]] = quotes
    return keys, bars, np.array(benchmark), np.array(passive), hashes


def actions(root, through, days, *, first_year=2022):
    grouped, hashes = defaultdict(list), {}
    known = set(days)
    for first, last in archive.years(through):
        if first.year < first_year:
            continue
        path = archive.action_file(root, first, last)
        # A shorter development replay can use the verified prefix of a complete year.
        if not path.exists():
            path = next((p for p in sorted(path.parent.glob(f"{first}_*.json"))
                         if str(last) <= p.stem[-10:] <= f"{last.year}-12-31"), path)
        data = archive.read_notices(path, first, date.fromisoformat(path.stem[-10:]))
        visible = [row for row in data["rows"] if row["ex"] <= str(last)]
        hashes[f"{first}_{last}"] = archive.fingerprint(archive.canonical(visible))
        for row in visible:
            if (row["ex"] not in known or not str(first) <= row["ex"] <= str(last)
                    or any(not isfinite(row[k]) or row[k] < 0 for k in ("cash", "shares"))):
                raise ValueError(f"分配记录日期或数值错配 {row['ex']}")
            grouped[row["ex"], row["code"]].append(row)
    return dict(grouped), hashes


def valuations(root, days):
    columns, hashes = {}, {}
    for day in signals(days):
        result = archive.valuation_rows(root / archive.FOLDER / archive.DB_NAME, day)
        if not result or len(result[0]) < MIN_RECENT_VALUES:
            raise ValueError(f"{day} 月末估值不足")
        rows, _ = result
        hashes[day] = archive.fingerprint(archive.canonical(rows))
        columns[day] = {code: (pe, pb) for code, _, _, pe, pb in rows}
    return columns, hashes


def load(root, through):
    calendar_update.restore(root)
    days = tuple(dates(through))
    events, notices = actions(root, through, days)
    ratios, values = valuations(root, days)
    keys, bars, index, passive, hashes = prices(root, days)
    return Tape(days, keys, bars, index, passive, events, ratios,
                dict(packages=hashes, distributions=notices, valuations=values))
