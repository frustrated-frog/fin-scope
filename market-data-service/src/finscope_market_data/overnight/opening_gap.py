"""Test a downside gap that is still open at 09:35 against two prior-session prices."""
from datetime import date
from math import isfinite, log

from pydantic import ValidationError

from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight.models import MinuteBar
from finscope_market_data.overnight.return_distribution import digest

VERSION = 'opening-unfilled-gap-v1'
THRESHOLD = .03
MAX_EXCESS = .03
SLOPE = 5.


def reference_day(day):
    prior = previous_session(date.fromisoformat(day))
    return str(prior) if prior else None


def freeze(db, day, codes, cohort_id):
    prior = reference_day(day)
    refs = {}
    if prior:
        # The effective view gives a live session precedence over the entire archived day.
        stamps = (prior + 'T14:30:00', prior + 'T15:00:00')
        for code in codes:
            rows = db.execute("""SELECT ended_at,payload FROM overnight_effective_minute
                WHERE code=? AND ended_at IN (?,?) ORDER BY ended_at""", (code, *stamps))
            prices = []
            for stamp, raw in rows:
                try:
                    bar = MinuteBar.model_validate_json(raw)
                except ValidationError:
                    continue
                if bar.ended_at.isoformat() == stamp and bar.amount > 0:
                    prices.append(bar.close)
            if len(prices) == len(stamps):
                refs[code] = prices
    return {'version': VERSION, 'cohortId': cohort_id, 'session': prior,
            'references': refs, 'referenceId': digest(refs)}


def valid(model, day, codes, cohort_id):
    if not isinstance(model, dict):
        return False
    refs = model.get('references')
    if (model.get('version') != VERSION or model.get('cohortId') != cohort_id
            or model.get('session') != reference_day(day) or not isinstance(refs, dict)
            or (refs and not model['session']) or not refs.keys() <= set(codes)):
        return False
    for pair in refs.values():
        if not isinstance(pair, list) or len(pair) != 2:
            return False
        if not all(type(price) in (int, float) and isfinite(price) and price > 0 for price in pair):
            return False
    return digest(refs) == model.get('referenceId')


def adjustment(model, code, bar):
    pair = model['references'].get(code)
    if not pair:
        return 0.
    # A selloff after a flat open or a full recovery by 09:35 does not qualify.
    gap = log(min(pair) / max(bar.open, bar.close))
    return SLOPE * max(0., min(MAX_EXCESS, gap - THRESHOLD))
