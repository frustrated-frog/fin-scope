"""Estimate the realized exposure of an existing ledger from its closing NAVs."""
from datetime import date, datetime

from fastapi import HTTPException

from ..risk_factors import BENCHMARK, SHANGHAI, close_cutoff, factor_report, market_factor
from . import account_risk
from .allocation_view import ledger_sample


def analyze(lab, version, source, day):
    today = datetime.now(SHANGHAI).date()
    if day and day > today:
        raise HTTPException(422, "截止日不能晚于今天")
    with lab.db() as db:
        db.execute("BEGIN")
        table = "paper_version" if source == "HISTORY" else "paper_account"
        if not db.execute(f"SELECT 1 FROM {table} WHERE id=?", (version,)).fetchone():
            raise HTTPException(404, "所选账本不存在")
        if day is None:
            query = ("""SELECT max(substr(p.value ->> '$.at',1,10))
                        FROM paper_version v, json_each(v.history,'$.curve') p
                        WHERE v.id=? AND substr(p.value ->> '$.at',12,5)='15:00'"""
                     if source == "HISTORY" else
                     """SELECT max(substr(at,1,10)) FROM paper_point
                        WHERE id=? AND substr(at,12,5)='15:00'""")
            latest = db.execute(query, (version,)).fetchone()[0]
            day = min(date.fromisoformat(latest), today) if latest else today
        start = account_risk.sample_start(day, 120)
        sample = ledger_sample(db, version, source, start, day)
    benchmark = account_risk.history(lab.index_store, BENCHMARK, start, day, 120)
    return factor_report(sample, [market_factor(benchmark)], close_cutoff(day))
