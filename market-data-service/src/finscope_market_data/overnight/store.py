import hashlib
import json
from datetime import timedelta
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
from threading import Lock
from time import monotonic

from finscope_market_data.overnight.models import MinuteBar
from finscope_market_data.overnight.history_quality import compare_history, validated_history


def compatible_volume(old, new):
    """Only round-off of source prices (sub-tick) and amount (half a yuan) is tolerated."""
    if old.ended_at != new.ended_at or old.volume is not None or new.volume is None:
        return False
    if abs(old.amount-new.amount)>0.501 or any(abs(getattr(old,k)-getattr(new,k))>0.000101 for k in ("open","high","low","close")):
        return False
    if old.amount==new.amount and all(getattr(old,k)==getattr(new,k) for k in ("open","high","low","close")):
        return True
    return new.volume>0 and old.low-0.005<=old.amount/new.volume<=old.high+0.005


class OvernightStore:
    def __init__(self, path: Path):
        self.path = path
        self._coverage_lock = Lock()
        self._coverage_key = None
        self._coverage_rows = ()
        self._coverage_through = None
        self._coverage_expires = 0.
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            # Backfill writes and paper-research snapshots share this local archive.
            # WAL lets a replay read committed bars while a backfill transaction is open.
            db.execute('PRAGMA journal_mode=WAL').fetchone()
            db.executescript('''
                CREATE TABLE IF NOT EXISTS overnight_data_revision (
                    id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL);
                INSERT OR IGNORE INTO overnight_data_revision VALUES(1,0);
                CREATE TABLE IF NOT EXISTS overnight_capture_plan (
                    id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS overnight_capture_run (
                    signal_date TEXT NOT NULL, cutoff TEXT NOT NULL, payload TEXT NOT NULL,
                    PRIMARY KEY(signal_date, cutoff));
                CREATE TABLE IF NOT EXISTS overnight_minute (
                    code TEXT NOT NULL, ended_at TEXT NOT NULL, payload TEXT NOT NULL,
                    PRIMARY KEY(code, ended_at));
                CREATE TABLE IF NOT EXISTS overnight_prediction (
                    id TEXT PRIMARY KEY, request_key TEXT UNIQUE NOT NULL,
                    generated_at TEXT NOT NULL, payload TEXT NOT NULL, inputs TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS overnight_outcome (
                    prediction_id TEXT NOT NULL, observed_at TEXT NOT NULL,
                    payload TEXT NOT NULL, PRIMARY KEY(prediction_id, observed_at));
                CREATE TABLE IF NOT EXISTS overnight_history_import (
                    code TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS overnight_historical_minute (
                    code TEXT NOT NULL, ended_at TEXT NOT NULL, payload TEXT NOT NULL,
                    PRIMARY KEY(code, ended_at));
                CREATE VIEW IF NOT EXISTS overnight_effective_minute AS
                    SELECT code, ended_at, payload FROM overnight_minute
                    UNION ALL
                    SELECT h.code, h.ended_at, h.payload FROM overnight_historical_minute h
                    WHERE NOT EXISTS (SELECT 1 FROM overnight_minute live WHERE live.code=h.code
                        AND live.ended_at>=substr(h.ended_at,1,10)||'T00:00:00'
                        AND live.ended_at<=substr(h.ended_at,1,10)||'T23:59:59');
            ''')

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            with db:
                yield db

    def save_bars(self, code, bars):
        with self.connect() as db:
            before = db.total_changes
            db.executemany('''INSERT INTO overnight_minute VALUES(?,?,?) ON CONFLICT(code,ended_at)
                DO UPDATE SET payload=excluded.payload WHERE payload!=excluded.payload''',
                [(code, b.ended_at.isoformat(), b.model_dump_json()) for b in bars])
            if db.total_changes > before:
                self.advance_revision(db)

    @staticmethod
    def advance_revision(db):
        db.execute('UPDATE overnight_data_revision SET version=version+1 WHERE id=1')

    def data_revision(self):
        with self.connect() as db:
            return db.execute('SELECT version FROM overnight_data_revision WHERE id=1').fetchone()[0]

    def research_bars(self, code, through, *, since=None):
        """Completed archived days may repair research inputs, never frozen forecasts."""
        with self.connect() as db:
            return self.read_research_bars(db, code, since.isoformat() if since else '', through.isoformat())

    @staticmethod
    def read_research_bars(db, code, first, last):
        bounds = (code, first, last)
        live = db.execute('SELECT payload FROM overnight_minute WHERE code=? AND ended_at BETWEEN ? AND ? ORDER BY ended_at',
                          bounds).fetchall()
        history = db.execute('SELECT payload FROM overnight_historical_minute WHERE code=? AND ended_at BETWEEN ? AND ? ORDER BY ended_at',
                             bounds).fetchall()
        from collections import defaultdict
        days, archived = defaultdict(list), defaultdict(list)
        for row in live:
            bar = MinuteBar.model_validate_json(row[0])
            days[bar.ended_at.date()].append(bar)
        for row in history:
            bar = MinuteBar.model_validate_json(row[0])
            archived[bar.ended_at.date()].append(bar)
        for day, bars in archived.items():
            if not days[day]:
                days[day] = bars
            elif len(days[day]) == 48:
                measured = {b.ended_at:b for b in bars if b.volume is not None}
                for bar in days[day]:
                    other = measured.get(bar.ended_at)
                    if other and compatible_volume(bar, other):
                        bar.volume = other.volume
            elif len(bars) == 48:
                try:
                    compare_history({b.ended_at.isoformat(): b for b in days[day]}, bars)
                except ValueError:
                    continue
                days[day] = bars
        return [bar for day in sorted(days) for bar in days[day]]

    def bars(self, code, through):
        with self.connect() as db:
            rows = db.execute('SELECT payload FROM overnight_effective_minute WHERE code=? AND ended_at<=? ORDER BY ended_at',
                              (code, through.isoformat())).fetchall()
        return [MinuteBar.model_validate_json(row[0]) for row in rows]

    def coverage(self, through):
        # Input bars end on five-minute boundaries. A new bar or history repair advances
        # the database revision. Never serve a later snapshot to an earlier clock.
        slot = through.replace(minute=through.minute // 5 * 5, second=0, microsecond=0)
        with self._coverage_lock, self.connect() as db:
            db.execute('BEGIN')
            revision = db.execute('SELECT version FROM overnight_data_revision WHERE id=1').fetchone()[0]
            # The lower bound is inclusive exactly at the slot boundary one year ago.
            key = revision, slot, through == slot
            if (self._coverage_key != key or monotonic() >= self._coverage_expires
                    or self._coverage_through > through):
                self._coverage_rows = self._read_coverage(db, through)
                self._coverage_key = key
                self._coverage_through = through
                self._coverage_expires = monotonic() + 240
            rows = self._coverage_rows
        return [{'instrumentCode': row[0], 'firstDate': row[1], 'lastDate': row[2],
                 'barCount': row[3], 'completeDays': row[4]} for row in rows]

    @staticmethod
    def _read_coverage(db, through):
        # Match overnight_effective_minute at the day boundary. Check live precedence
        # once per historical day instead of once for every five-minute row.
        cursor = db.execute("""WITH daily AS (
                SELECT code,substr(ended_at,1,10) day,COUNT(*) bars FROM overnight_minute
                WHERE ended_at BETWEEN ?1 AND ?2 GROUP BY code,day
                UNION ALL
                SELECT code,day,bars FROM (
                    SELECT code,substr(ended_at,1,10) day,COUNT(*) bars FROM overnight_historical_minute
                    WHERE ended_at BETWEEN ?1 AND ?2 GROUP BY code,day
                ) h WHERE NOT EXISTS (
                    SELECT 1 FROM overnight_minute live WHERE live.code=h.code
                    AND live.ended_at BETWEEN h.day||'T00:00:00' AND h.day||'T23:59:59')
            ) SELECT code, MIN(day), MAX(day), SUM(bars), SUM(CASE WHEN bars=48 THEN 1 ELSE 0 END)
              FROM daily GROUP BY code ORDER BY MAX(day) DESC,code""",
            ((through - timedelta(days=365)).isoformat(), through.isoformat()))
        rows = []
        while batch := cursor.fetchmany(256):
            rows.extend(batch)
        return tuple(rows)

    def import_history(self, code, bars, source, now):
        """Stage history separately; never replace captured days or frozen reports."""
        if not bars:
            raise ValueError('历史分钟数据为空，保留上次导入状态')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            existing = {row[0]: MinuteBar.model_validate_json(row[1]) for row in db.execute(
                'SELECT ended_at,payload FROM overnight_minute WHERE code=?', (code,))}
            days = {stamp[:10] for stamp in existing}
            bars, quality = validated_history(existing, bars)
            previous = dict(db.execute("SELECT ended_at,payload FROM overnight_historical_minute WHERE code=?",(code,)))
            additions = [bar for bar in bars if str(bar.ended_at.date()) not in days
                         and bar.ended_at.isoformat() not in previous]
            before = db.total_changes
            inserts, updates = [], []
            for bar in bars:
                stamp=bar.ended_at.isoformat()
                if stamp not in previous:
                    inserts.append((code,stamp,bar.model_dump_json()))
                elif bar.volume is not None:
                    original=MinuteBar.model_validate_json(previous[stamp])
                    if compatible_volume(original,bar):
                        updates.append((bar.volume,code,stamp))
            db.executemany("INSERT INTO overnight_historical_minute VALUES(?,?,?)",inserts)
            db.executemany("UPDATE overnight_historical_minute SET payload=json_set(payload,'$.volume',?) WHERE code=? AND ended_at=?",updates)
            if db.total_changes > before:
                self.advance_revision(db)
            result = {'sourceCode': source, 'importedAt': now.isoformat(), 'addedBars': len(additions),
                      'addedDays': len({bar.ended_at.date() for bar in additions}), **quality,
                      'firstDate': str(bars[0].ended_at.date()) if bars else None,
                      'lastDate': str(bars[-1].ended_at.date()) if bars else None}
            db.execute('INSERT INTO overnight_history_import VALUES(?,?) ON CONFLICT(code) DO UPDATE SET payload=excluded.payload',
                       (code, json.dumps(result)))
        return result

    def history_import(self, code):
        with self.connect() as db:
            row = db.execute('SELECT payload FROM overnight_history_import WHERE code=?', (code,)).fetchone()
        return json.loads(row[0]) if row else None

    def history_watermarks(self):
        with self.connect() as db:
            return {code: (last, imported) for code, last, imported in db.execute('''
                SELECT code, json_extract(payload,'$.lastDate'), json_extract(payload,'$.importedAt')
                FROM overnight_history_import''')}

    def freeze(self, request, report, inputs):
        identity = {'request': request.model_dump(mode='json', by_alias=True),
                    'modelVersion': report['modelVersion']}
        legacy = json.dumps(identity, sort_keys=True)
        cohort = (report.get('jointResearch') or {}).get('cohort', 'CUSTOM')
        key = json.dumps({**identity, 'cohort': cohort}, sort_keys=True)
        with self.connect() as db:
            old = db.execute('SELECT payload FROM overnight_prediction WHERE request_key=?', (legacy,)).fetchone()
            if old:
                previous = json.loads(old[0])
                if (previous.get('jointResearch') or {}).get('cohort', 'CUSTOM') == cohort:
                    return previous
            elif cohort == 'CUSTOM':
                key = legacy
            identifier = hashlib.sha256(key.encode()).hexdigest()
            report = {**report, 'id': identifier, 'request': request.model_dump(mode='json', by_alias=True)}
            db.execute('INSERT OR IGNORE INTO overnight_prediction VALUES(?,?,?,?,?)',
                (identifier, key, report['generatedAt'], json.dumps(report), json.dumps(inputs)))
            return json.loads(db.execute('SELECT payload FROM overnight_prediction WHERE id=?', (identifier,)).fetchone()[0])

    def iter_history(self, limit=None):
        # Stream every archive, including records older than the display window.
        query = """SELECT p.payload, o.payload FROM overnight_prediction p
                   LEFT JOIN overnight_outcome o ON o.prediction_id=p.id AND o.observed_at=(
                       SELECT MAX(observed_at) FROM overnight_outcome WHERE prediction_id=p.id)
                   ORDER BY p.generated_at DESC, p.id"""
        with self.connect() as db:
            cursor = db.execute(query + (' LIMIT ?' if limit is not None else ''),
                                (limit,) if limit is not None else ())
            for row in cursor:
                yield {**json.loads(row[0]), 'outcome': json.loads(row[1]) if row[1] else None}

    def archive_summary(self):
        with self.connect() as db:
            row = db.execute("""SELECT COUNT(*), MIN(generated_at), MAX(generated_at),
                COUNT(DISTINCT json_extract(payload, '$.signalDate')),
                SUM(CASE WHEN json_extract(payload, '$.closeDirection.upProbability') IS NOT NULL
                    THEN 1 ELSE 0 END) FROM overnight_prediction""").fetchone()
        return {'recordCount': row[0], 'firstGeneratedAt': row[1], 'lastGeneratedAt': row[2],
                'signalDays': row[3], 'directionCount': row[4] or 0}

    def history(self, limit=50):
        return list(self.iter_history(limit))

    def plan(self):
        with self.connect() as db:
            row = db.execute('SELECT payload FROM overnight_capture_plan WHERE id=1').fetchone()
        return json.loads(row[0]) if row else {'enabled': False, 'instrumentCodes': [], 'costBps': 20}

    def save_plan(self, plan):
        with self.connect() as db:
            db.execute('INSERT INTO overnight_capture_plan VALUES(1,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload',
                       (json.dumps(plan),))
        return plan

    def claim_run(self, run):
        with self.connect() as db:
            return db.execute('INSERT OR IGNORE INTO overnight_capture_run VALUES(?,?,?)',
                (run['signalDate'], run['cutoff'], json.dumps(run))).rowcount == 1

    def finish_run(self, run):
        with self.connect() as db:
            db.execute('UPDATE overnight_capture_run SET payload=? WHERE signal_date=? AND cutoff=?',
                       (json.dumps(run), run['signalDate'], run['cutoff']))

    def runs(self, limit=30):
        with self.connect() as db:
            rows = db.execute('SELECT payload FROM overnight_capture_run ORDER BY signal_date DESC, cutoff DESC LIMIT ?',
                              (limit,)).fetchall()
        return [json.loads(row[0]) for row in rows]

    def outcome(self, identifier, now, result):
        with self.connect() as db:
            db.execute('INSERT OR IGNORE INTO overnight_outcome VALUES(?,?,?)',
                       (identifier, now.isoformat(), json.dumps(result)))
