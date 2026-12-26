"""Local weekly research release for comparing the two tail scans after 14:45."""
from datetime import date, datetime, time, timedelta
import json
from math import isfinite
from pathlib import Path

from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight import continuation, morning_pairwise
from finscope_market_data.overnight.return_distribution import digest

VERSION = 'overnight-weekly-morning-rank-v1'
DIRECTORY = 'overnight-morning-rank'
DIMENSION = len(continuation.inputs([0.] * len(continuation.FEATURES)))


def monday(signal):
    return signal - timedelta(days=signal.weekday())


def location(database, signal):
    return Path(database).parent / DIRECTORY / f'{monday(signal)}.json'


def valid(value, signal):
    """Require a release made after the prior close and strictly before the research week."""
    try:
        week = monday(signal)
        last = previous_session(week)
        if not last:
            return False
        model, source = value['model'], value['source']
        started = datetime.fromisoformat(source['asOf'])
        created = datetime.fromisoformat(value['createdAt'])
        close = datetime.combine(last, time(15))
        return (value['version'] == VERSION and value['ranker'] == morning_pairwise.VERSION
                and value['eligible'] is False and source['scan'] == 'price' and source['last'] == str(last)
                and close < started <= created and created.date() < week <= signal
                and model['asOf'] == str(week)
                and date.fromisoformat(source['first']) <= date.fromisoformat(model['lower'])
                <= date.fromisoformat(model['first']) < date.fromisoformat(model['through']) <= last
                and type(model['days']) is int and model['days'] >= morning_pairwise.MIN_TRAINING_DAYS
                and type(model['pairs']) is int and model['pairs'] >= model['days']
                and isinstance(model['coefficients'], list)
                and len(model['coefficients']) == DIMENSION
                and all(type(n) in (int, float) and isfinite(n) for n in model['coefficients'])
                and all(isinstance(source[k], str) and len(source[k]) == 64
                        for k in ('inputId', 'listsId', 'actionsId', 'universeId'))
                and value['fingerprint'] == digest({k: v for k, v in value.items() if k != 'fingerprint'}))
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return False


def load(database, signal):
    path = location(database, signal)
    if not path.is_file():
        return None
    value = json.loads(path.read_text(encoding='utf-8'))
    if not valid(value, signal):
        raise ValueError('Invalid weekly morning ranking release')
    return value
