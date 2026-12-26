"""Read a historical scan once to prepare a separate, action-checked weekly ranker."""
from contextlib import closing
from datetime import date, datetime, time, timedelta
import hashlib
import json
from pathlib import Path
import sqlite3

from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight import morning_pairwise, morning_rank_model as release
from finscope_market_data.overnight import morning_scan_panel, morning_scan_replay, opening_scan_archive
from finscope_market_data.overnight import opening_scan_replay
from finscope_market_data.overnight.return_distribution import digest
from finscope_market_data.providers.baostock_actions import BaostockActionProvider


def action_history(db, codes, through):
    """Require the last coverage record. Keep ex-dates from all earlier verified notices."""
    rows, known, inputs = {}, {}, []
    for code, stamp, raw in db.execute('''SELECT code, received_at, payload FROM overnight_action_verification
            WHERE received_at < ? ORDER BY code, received_at''', (through.isoformat(),)):
        if code not in codes:
            continue
        value = json.loads(raw)
        first, last, excluded = value['fromDate'], value['throughDate'], value['exDates']
        if (value['instrumentCode'] != code or value['receivedAt'] != stamp or value['status'] != 'COVERED'
                or value['source'] != BaostockActionProvider.source or not isinstance(excluded, list)
                or not first <= last < str(datetime.fromisoformat(stamp).date())
                or datetime.fromisoformat(stamp) >= through
                or any(str(date.fromisoformat(d)) != d for d in [first, last, *excluded])
                or any(not first <= d <= last for d in excluded)
                or any(r['ex_date'] not in excluded for r in value.get('dividends', []))):
            raise ValueError('Invalid action coverage for weekly morning ranking')
        known.setdefault(code, set()).update(excluded)
        rows[code] = first, last, known[code]
        inputs.append((code, stamp, digest(value)))
    return rows, digest(inputs)


def verified(coverage, start, exit_day):
    if not coverage:
        return False
    first, last, excluded = coverage
    return first <= start and exit_day <= last and not any(start < day <= exit_day for day in excluded)


def train(panel, coverage, week):
    dates = panel.dates.tolist()
    before = len(dates)
    first = max(6, before - morning_scan_replay.LOOKBACK)
    blocks = {}
    for i in range(first, before - 1):
        keys, x = morning_pairwise.ranked_inputs(panel, 'price', i)
        eligible = {code for code, _ in keys if verified(coverage.get(code), dates[i - 6], dates[i + 1])}
        blocks[i] = morning_pairwise.differences(panel, i, keys, x, eligible=eligible)
    return morning_pairwise.fit([*dates, str(week)], blocks, first, before)


def prepare(database, codes, first, clock):
    started = clock()
    week = release.monday(started.date()) + timedelta(days=7)
    last = previous_session(week)
    if not last or started <= datetime.combine(last, time(15)):
        raise ValueError('Wait for the last verified close before preparing the next week')
    dates = list(opening_scan_replay.sessions(first, last))
    universe = opening_scan_replay.validate_universe(codes)
    counts = dict.fromkeys(sorted(universe), 0)
    signature = hashlib.sha256()
    with closing(sqlite3.connect(Path(database).resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        coverage, actions_id = action_history(db, universe, started)
        tape = opening_scan_archive.sessions(db, dates, counts, signature)
        panel = morning_scan_panel.collect(tape, dates, codes)
    model = train(panel, coverage, week)
    if 'coefficients' not in model:
        raise ValueError(f"Only {model['days']} training days with both classes and verified actions")
    source = dict(first=dates[0], last=dates[-1], asOf=started.isoformat(), scan='price', stocks=len(codes),
                  covered=len(coverage), bars=sum(counts.values()), inputId=signature.hexdigest(),
                  listsId=digest(panel.lists['price']), universeId=digest(sorted(codes)), actionsId=actions_id)
    value = dict(version=release.VERSION, ranker=morning_pairwise.VERSION, source=source, model=model,
                 createdAt=clock().isoformat(), eligible=False)
    value['fingerprint'] = digest(value)
    if not release.valid(value, week):
        raise ValueError('Weekly morning ranking release outside the permitted time window')
    return value
