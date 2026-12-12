"""Fill completed candidate sessions without altering the live or overnight archives."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime
from itertools import islice
import sqlite3
from time import monotonic

from pydantic import TypeAdapter

from ..overnight.history_quality import compare_history
from ..overnight.models import MinuteBar
from ..providers.baostock_minutes import BaostockMinuteHistoryProvider
from ..providers.base import ProviderError
from .engine import SHANGHAI

BARS = TypeAdapter(list[MinuteBar])


def fetch(item):
    code, dates = item
    through = datetime.fromisoformat(max(dates) + "T15:00")
    symbol = code + (".SH" if code.startswith("6") else ".SZ")
    for attempt in range(2):
        try:
            bars = BaostockMinuteHistoryProvider().fetch(symbol, through, start=date.fromisoformat(min(dates)))
        except ProviderError as error:
            if attempt or not error.retryable or error.error_type == "TIMEOUT":
                return code, {}, error.error_type
            continue
        except (OSError, ValueError) as error:
            return code, {}, type(error).__name__
        sessions = defaultdict(list)
        for bar in bars:
            day = bar.ended_at.date().isoformat()
            if day in dates:
                sessions[day].append(bar)
        return code, sessions, None


def supplement(root, missing, features, *, seconds=300):
    """One bounded request per symbol range. Keep only requested, complete source-days."""
    result, errors = {}, {}
    cutoff = datetime.now(SHANGHAI).replace(tzinfo=None)
    pending = defaultdict(set)
    deadline = monotonic() + seconds

    def accept(key, bars):
        if not bars or any(str(b.ended_at.date()) != key[0] for b in bars):
            return False
        values = features(bars)
        if not values:
            return False
        try:
            compare_history({b.ended_at.isoformat(): b for b in missing[key]}, bars)
        except ValueError:
            errors[key] = "PRICE_CONFLICT"
            return False
        result[key] = values
        return True

    if not missing:
        return result, errors
    with closing(sqlite3.connect(root / "paper-cross-minutes.db", timeout=10)) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS candidate_session(
            day TEXT, code TEXT, bars BLOB NOT NULL, PRIMARY KEY(day,code))""")
        for key in missing:
            day, code = key
            if datetime.fromisoformat(day + "T15:00") > cutoff:
                errors[key] = "INCOMPLETE_SESSION"
                continue
            row = db.execute("SELECT bars FROM candidate_session WHERE day=? AND code=?", key).fetchone()
            if row and accept(key, BARS.validate_json(row[0])):
                continue
            if key not in errors:
                pending[code].add(day)
        queue = iter(pending.items())
        failures = 0
        with ThreadPoolExecutor(max_workers=4) as pool:
            while monotonic() < deadline and failures < 16:
                batch = list(islice(queue, 4))
                if not batch:
                    break
                for code, sessions, error in pool.map(fetch, batch):
                    failures = failures + 1 if error and error != "NO_HISTORY" else 0
                    with db:
                        for day in pending[code]:
                            key = day, code
                            bars = sessions.get(day)
                            if accept(key, bars):
                                db.execute("INSERT OR IGNORE INTO candidate_session VALUES(?,?,?)",
                                           (*key, BARS.dump_json(bars)))
                            else:
                                errors.setdefault(key, error or "INCOMPLETE_SESSION")
        for code, dates in queue:
            for day in dates:
                errors[day, code] = "FETCH_LIMIT"
    return result, errors
