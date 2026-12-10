"""Quarterly consolidated CNY statement amounts, as disclosed at the decision cutoff."""
from bisect import bisect_right
from collections import defaultdict
from contextlib import closing
from datetime import date, timedelta
import sqlite3

from .research_archive import DB_NAME


def previous_quarter(period):
    end = date.fromisoformat(period)
    return (date(end.year, end.month - 2, 1) - timedelta(days=1)).isoformat()


class StatementHistory:
    def __init__(self, root, codes, through):
        self.versions = defaultdict(lambda: defaultdict(dict))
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

    def quarters(self, code, cutoff):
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
        for _ in range(4):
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
