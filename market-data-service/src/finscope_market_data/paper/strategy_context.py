"""Facts known by the previous completed session, identically frozen for replay and live use."""
from bisect import bisect_right
from datetime import date, timedelta
import json
from pathlib import Path
import sqlite3

from ..forecast.trading_calendar import previous_session
from ..research_fundamentals import FinancialHistory
from ..research_statements import StatementHistory, quality_factors
from .releases.events_v1 import NewsArchive


def for_sessions(root, codes, days):
    known = {day: previous_session(date.fromisoformat(day)) for day in days}
    valid = sorted(str(d) for d in known.values() if d)
    if not valid:
        return {}
    root = Path(root)
    history = FinancialHistory(root, valid[0], valid[-1])
    statements = StatementHistory(root, codes, valid[-1] + "T23:59:59.999999")
    valuation_days = sorted(history.valuations)
    news_days = str(date.fromisoformat(valid[0]) - timedelta(days=6))
    path = root / "alpha-news-source.json"
    archive = None
    if path.is_file():
        candidate = Path(json.loads(path.read_text()).get("path", ""))
        if candidate.is_file():
            try:
                archive = NewsArchive(candidate, news_days, valid[-1])
            except sqlite3.Error:
                pass
    result = {}
    for day in days:
        if not known[day]:
            continue
        prior = str(known[day])
        cutoff = prior + "T23:59:59.999999"
        index = bisect_right(valuation_days, prior)
        valuation = valuation_days[index - 1] if index else None
        observations = history.valuations.get(valuation, {})
        industries = history.industries(prior)
        names = {observations[c][0]: c for c in codes if c in observations}
        since = str(known[day] - timedelta(days=5))
        events, feeds = archive.window(since, cutoff, names) if archive else ({}, {})
        per_code = {}
        for code in codes:
            row = observations.get(code)
            filing = history.report(code, cutoff)
            quarters = statements.quarters(code, cutoff)
            per_code[code] = dict(
                knownThrough=prior, industry=industries.get(code),
                valuation=dict(day=valuation, cap=row[1], pe=row[2], pb=row[3]) if row else None,
                filing={k: filing[k] for k in ("period", "effective", "roe", "profit", "revenue")} if filing else None,
                quarters=quarters, quality=quality_factors(quarters, industries.get(code)),
                newsCoverageDays=len(feeds) if archive else None,
                events=[{k: event[k] for k in ("kind", "at", "published")} for event in events.get(code, [])[-8:]],
            )
        result[day] = per_code
    return result
