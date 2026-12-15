"""Read-only, common-period comparisons. No backfill or recalculation of the trading book."""
from collections import Counter
from contextlib import closing
from datetime import datetime
from math import isfinite
from pathlib import Path
import sqlite3

from .discovery.daily_matrix import ZONE
from .research_archive import DB_NAME
from .research_fundamentals import FinancialHistory

INTERVAL = 60
MIN_INTERVAL = 20


def finite(value, scale=1):
    if value is not None and isfinite(value * scale):
        return round(value * scale, 5)
    return None


def repricing(old, current):
    if not old or not current:
        return {}
    _, cap0, pe0, _ = old
    _, cap, pe, _ = current
    if not all(v and isfinite(v) and v > 0 for v in (cap0, cap, pe0, pe)):
        return {}
    return dict(capChange=finite(cap / cap0 - 1, 100), peChange=finite(pe / pe0 - 1, 100),
                earningsChange=finite((cap / cap0) / (pe / pe0) - 1, 100))


def industry_snapshot(root: Path):
    path = root / DB_NAME
    if not path.is_file():
        return {"reason": "尚无财务研究档案", "companies": []}
    now = datetime.now(ZONE).replace(tzinfo=None).isoformat()
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        days = [d for d, in db.execute("SELECT day FROM partition_log WHERE kind='valuation' "
                                       "AND day<=? AND n>0 ORDER BY day DESC LIMIT ?", (now[:10], INTERVAL + 1))]
        if not days:
            return {"reason": "尚无已完成的估值截面", "companies": []}
        day = days[0]
        interval = INTERVAL if len(days) > INTERVAL else MIN_INTERVAL
        base = days[interval] if len(days) > interval else None
        old = {r[0]: r[1:] for r in db.execute("SELECT code,name,cap,pe,pb FROM valuation WHERE day=?", (base,))}
    history = FinancialHistory(root, day, day)
    industries = history.industries(day)
    # Require a broad release before switching to a new quarter. Use the same vintage for all sectors.
    reports = {(r["period"], r["code"]): r for r in history.versions if r["effective"] <= now}
    counts = Counter(period for period, code in reports if industries.get(code))
    covered = sum(bool(v) for v in industries.values())
    periods = sorted((p for p, count in counts.items() if count >= covered * .6), reverse=True)
    quarter = periods[0] if periods else None
    prior = periods[1] if len(periods) > 1 else None
    companies = []
    for code, (name, cap, pe, pb) in history.valuations.get(day, {}).items():
        sector = industries.get(code)
        if not sector:
            continue
        current = reports.get((quarter, code), {})
        previous = reports.get((prior, code), {})
        companies.append(dict(code=code, name=name, sector=sector, pe=finite(pe), pb=finite(pb),
                              announced=current.get("notice"), effective=current.get("effective"),
                              revenue=finite(current.get("revenue"), 100), profit=finite(current.get("profit"), 100),
                              priorProfit=finite(previous.get("profit"), 100), roe=finite(current.get("roe"), 100),
                              **repricing(old.get(code), (name, cap, pe, pb))))
    return dict(day=day, base=base, interval=interval if base else None, quarter=quarter, prior=prior, members=covered,
                membership=max(history.industry_changes, default=None), companies=companies,
                reason=None if companies else "估值日缺少可匹配的行业成分")
