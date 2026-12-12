"""Quarterly consolidated CNY statement amounts, as disclosed at the decision cutoff."""
from bisect import bisect_right
from collections import defaultdict
from contextlib import closing
from datetime import date, timedelta
from math import isfinite
import sqlite3

from .research_archive import DB_NAME


QUALITY_FIELDS = (
    ("cash_conversion_ttm", "TTM 经营现金流 / 净利润", "倍"),
    ("accruals_to_assets", "TTM 应计利润 / 平均资产", "%"),
    ("asset_growth_yoy", "总资产同比", "%"),
    ("cash_roa_ttm", "TTM 经营现金流 / 平均资产", "%"),
    ("profitable_quarters", "近四季盈利季数", "季"),
)
FINANCIAL_INDUSTRIES = {"银行", "保险", "证券", "多元金融", "非银金融", "881155", "881156", "881157", "881283"}


def quality_factors(quarters, industry):
    values = dict.fromkeys(key for key, _, _ in QUALITY_FIELDS)
    if len(quarters) != 4:
        return values
    latest, prior = quarters[0].get("assetsEnd"), quarters[-1].get("assetsStart")
    assets = None
    if all(v is not None and isfinite(v) and v > 0 for v in (latest, prior)):
        assets = (latest + prior) / 2
        values["asset_growth_yoy"] = latest / prior - 1
    profits = [q.get("netProfit") for q in quarters]
    profit = None
    if all(p is not None and isfinite(p) for p in profits):
        profit = sum(profits)
        values["profitable_quarters"] = sum(p > 0 for p in profits)
    flows = [q.get("operatingCashFlow") for q in quarters]
    if not assets or not industry or industry in FINANCIAL_INDUSTRIES or not all(
        c is not None and isfinite(c) for c in flows
    ):
        return values
    cash = sum(flows)
    values["cash_roa_ttm"] = cash / assets
    if profit is not None:
        values["accruals_to_assets"] = (profit - cash) / assets
        if profit > assets * 0.0001:
            values["cash_conversion_ttm"] = cash / profit
    return values


def previous_quarter(period):
    end = date.fromisoformat(period)
    return (date(end.year, end.month - 2, 1) - timedelta(days=1)).isoformat()


class StatementHistory:
    def __init__(self, root, codes, through):
        self.versions = defaultdict(lambda: defaultdict(dict))
        self.disclosures = {}
        self.quality_cache = {}
        path = root / DB_NAME
        if not path.is_file() or not codes:
            return
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='statement_value'").fetchone():
                return
            symbols = sorted(set(codes))
            for offset in range(0, len(symbols), 500):
                batch = symbols[offset:offset + 500]
                placeholders = ",".join("?" for _ in batch)
                for code, period, kind, at, amount in db.execute(
                    f"""SELECT code,period,kind,effective,amount FROM statement_value
                        WHERE code IN ({placeholders}) AND effective<=? ORDER BY effective""",
                    (*batch, through),
                ):
                    self.versions[code][period].setdefault(kind, []).append((at, amount))

        for code, periods in self.versions.items():
            self.disclosures[code] = sorted({at for fields in periods.values() for series in fields.values()
                                             for at, _ in series})

    def quality(self, code, cutoff, industry):
        dates = self.disclosures.get(code, ())
        version = bisect_right(dates, cutoff)
        applicable = bool(industry and industry not in FINANCIAL_INDUSTRIES)
        prior = self.quality_cache.get(code)
        if prior is None or prior[:2] != (version, applicable):
            quarters = self.quarters(code, dates[version - 1]) if version else []
            prior = (version, applicable, quality_factors(quarters, industry))
            self.quality_cache[code] = prior
        return prior[2]

    def quarters(self, code, cutoff, *, count=4):
        available = {}
        for period, fields in self.versions.get(code, {}).items():
            period_values = {}
            for kind, series in fields.items():
                i = bisect_right(series, cutoff, key=lambda row: row[0])
                if i:
                    period_values[kind] = series[i - 1][1]
            if period_values:
                available[period] = period_values
        if not available:
            return []
        period = max(available)
        result = []
        for _ in range(count):
            current = available.get(period, {})
            prior_period = previous_quarter(period)
            prior = available.get(prior_period, {})
            row = dict(period=period, assetsStart=prior.get("totalAssets"), assetsEnd=current.get("totalAssets"))
            for field in ("netProfit", "operatingCashFlow"):
                amount = current.get(field)
                before = 0 if period.endswith("-03-31") else prior.get(field)
                row[field] = amount - before if amount is not None and before is not None else None
            result.append(row)
            period = prior_period
        return result
