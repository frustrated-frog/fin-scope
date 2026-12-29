"""Durable leases and audit records for the automatic research workflow."""
import json
from datetime import datetime, timedelta
from uuid import uuid4


class AutomationStore:
    def __init__(self, overnight_store):
        self.store = overnight_store
        with self.store.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS overnight_automation_meta (
                    key TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS overnight_automation_job (
                    key TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS overnight_job_phase_started
                    ON overnight_automation_job(json_extract(payload,'$.phase'),
                        json_extract(payload,'$.startedAt') DESC,key DESC);
            ''')

    def get(self, key):
        with self.store.connect() as db:
            row = db.execute('SELECT payload FROM overnight_automation_meta WHERE key=?', (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, key, value):
        with self.store.connect() as db:
            db.execute('INSERT INTO overnight_automation_meta VALUES(?,?) ON CONFLICT(key) DO UPDATE SET payload=excluded.payload',
                       (key, json.dumps(value)))

    def put_once(self, key, value):
        with self.store.connect() as db:
            db.execute('INSERT OR IGNORE INTO overnight_automation_meta VALUES(?,?)', (key, json.dumps(value)))
            return json.loads(db.execute('SELECT payload FROM overnight_automation_meta WHERE key=?', (key,)).fetchone()[0])

    def freeze_window(self, key, clock, start, end, build):
        """Check the decision clock after obtaining the SQLite write lock. Never amend a frozen value."""
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            old = db.execute('SELECT payload FROM overnight_automation_meta WHERE key=?', (key,)).fetchone()
            if old:
                return json.loads(old[0])
            now = clock()
            if not start <= now < end:
                return None
            value = build(now)
            raw = json.dumps(value, allow_nan=False)
            if not now <= clock() < end:
                return None
            db.execute('INSERT INTO overnight_automation_meta VALUES(?,?)', (key, raw))
            return value

    def jobs(self, limit=100, history=False, phase=None):
        with self.store.connect() as db:
            if phase or history:
                rows = db.execute('''SELECT payload FROM overnight_automation_job
                    WHERE json_extract(payload, '$.phase')=?
                    ORDER BY json_extract(payload,'$.startedAt') DESC,key DESC LIMIT ?''',
                    (phase or 'HISTORY', limit)).fetchall()
            else:
                rows = db.execute('''SELECT payload FROM overnight_automation_job
                    WHERE COALESCE(json_extract(payload, '$.phase'), '') NOT IN ('HISTORY','JOINT','ACTIONS','CONTEXT','PREWARM','INDEX_HISTORY')
                    ORDER BY json_extract(payload,'$.startedAt') DESC,key DESC LIMIT ?''', (limit,)).fetchall()
        return [json.loads(row[0]) for row in rows]

    def history_exclusions(self, now, policy):
        """Skip known cooldowns and finished jobs in bulk. claim() still owns every lease."""
        prefix = 'overnightHistoryRetry:'
        with self.store.connect() as db:
            blocked = {key[len(prefix):] for (key,) in db.execute('''
                SELECT key FROM overnight_automation_meta
                WHERE key GLOB ? AND json_extract(payload,'$.retryAfter') > ?''',
                (prefix + '*', now.isoformat()))}
            rows = db.execute('''SELECT key FROM overnight_automation_job
                WHERE key GLOB ? AND (json_extract(payload,'$.status')='COMPLETED'
                    OR (json_extract(payload,'$.policyVersion')=? AND
                        (json_extract(payload,'$.status')='PARTIAL' OR json_extract(payload,'$.attempts')>=3)))''',
                (f'{now.date()}|HISTORY|*', policy))
            blocked.update(key.rsplit('|', 1)[1] for (key,) in rows)
        return blocked

    def last_backfill_failure(self, error_type, now):
        """Read a recent source-wide refusal, including jobs that finished after midnight."""
        with self.store.connect() as db:
            return self.recent_failure(db, error_type, now)

    @staticmethod
    def recent_failure(db, error_type, now):
        """Also usable with a read-only connection from an offline research command."""
        failures = db.execute('''SELECT json_extract(payload,'$.finishedAt') FROM overnight_automation_job
            WHERE key>=? AND key<? AND json_extract(payload,'$.phase') IN ('HISTORY','ACTIONS')
            AND json_extract(payload,'$.status')='FAILED' AND json_extract(payload,'$.errorType')=?
            ORDER BY json_extract(payload,'$.finishedAt') DESC''',
            (str(now.date() - timedelta(days=1)), str(now.date() + timedelta(days=1)), error_type))
        for (stamp,) in failures:
            try:
                failed_at = datetime.fromisoformat(stamp)
            except (TypeError, ValueError):
                continue
            if failed_at.tzinfo == now.tzinfo:
                return failed_at
        return None

    def job(self, key):
        with self.store.connect() as db:
            row = db.execute('SELECT payload FROM overnight_automation_job WHERE key=?', (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def iter_jobs(self, phase):
        """Evidence scans must not inherit the UI's latest-100 truncation."""
        cursor = ''
        while True:
            with self.store.connect() as db:
                rows = db.execute('''SELECT key, payload FROM overnight_automation_job
                    WHERE key>? AND json_extract(payload, '$.phase')=? ORDER BY key LIMIT 200''',
                    (cursor, phase)).fetchall()
            if not rows:
                return
            for key, payload in rows:
                cursor = key
                yield json.loads(payload)

    def claim(self, key, now, metadata):
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT payload FROM overnight_automation_job WHERE key=?', (key,)).fetchone()
            old = json.loads(row[0]) if row else {}
            changed_policy = bool(old and metadata.get('policyVersion')
                and metadata['policyVersion'] != old.get('policyVersion')
                and old.get('status') in {'FAILED', 'PARTIAL'})
            if old:
                age = now - datetime.fromisoformat(old['startedAt'])
                if not changed_policy and (old['status'] not in {'FAILED', 'RUNNING'} or old['attempts'] >= 3):
                    return None
                if (old.get('phase') == 'DISCOVER' and old['status'] == 'FAILED'
                        and old.get('retryAfter') and now < datetime.fromisoformat(old['retryAfter'])):
                    return None
                lease = timedelta(minutes=2 if old.get('phase') == 'DISCOVER' else 10)
                if age < timedelta(seconds=60) or (old['status'] == 'RUNNING' and age < lease):
                    return None
            value = {**metadata, 'key': key, 'status': 'RUNNING', 'startedAt': now.isoformat(),
                     'attempts': 1 if changed_policy else old.get('attempts', 0) + 1, 'token': uuid4().hex}
            if changed_policy:
                value['previousFailure'] = {field: old.get(field) for field in
                    ('status', 'reason', 'errorType', 'startedAt', 'finishedAt', 'attempts', 'policyVersion')}
            elif old.get('previousFailure'):
                value['previousFailure'] = old['previousFailure']
            db.execute('INSERT INTO overnight_automation_job VALUES(?,?) ON CONFLICT(key) DO UPDATE SET payload=excluded.payload',
                       (key, json.dumps(value)))
            return value

    def finish(self, job, now, **result):
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT payload FROM overnight_automation_job WHERE key=?', (job['key'],)).fetchone()
            current = json.loads(row[0]) if row else {}
            if current.get('token') == job['token'] and current.get('status') == 'RUNNING':
                db.execute('UPDATE overnight_automation_job SET payload=? WHERE key=?',
                           (json.dumps({**current, **result, 'finishedAt': now.isoformat()}), job['key']))

    def training_progress(self, job, now, stage, components):
        with self.store.connect() as db:
            updated = db.execute('''UPDATE overnight_automation_job SET payload=json_set(payload,
                '$.trainingStage',?,'$.progressAt',?,'$.componentStatus',json(?))
                WHERE key=? AND json_extract(payload,'$.token')=?
                AND json_extract(payload,'$.status')='RUNNING' ''',
                (stage, now.isoformat(), json.dumps(components), job['key'], job['token'])).rowcount
        if updated != 1:
            raise ValueError('训练任务租约已更新，旧任务不能更新进度')

    def miss(self, key, now, metadata):
        value = {**metadata, 'key': key, 'status': 'MISSED', 'startedAt': now.isoformat(),
                 'finishedAt': now.isoformat(), 'attempts': 0, 'reason': '服务未在有效窗口内完成；不回填盘后数据'}
        with self.store.connect() as db:
            db.execute('INSERT OR IGNORE INTO overnight_automation_job VALUES(?,?)', (key, json.dumps(value)))

    def miss_holding_window(self, day, now):
        key = f'{day}|HOLDING|MISSED'
        value = dict(key=key, phase='PREDICT', mode='AFTER_CLOSE_HOLDING', signalDate=str(day),
                     cutoff='15:00', status='MISSED', startedAt=now.isoformat(), finishedAt=now.isoformat(),
                     attempts=0, reason='盘后窗口未收到有效账本或调度中断，无法确认当时持仓')
        with self.store.connect() as db:
            db.execute("""INSERT OR IGNORE INTO overnight_automation_job(key,payload)
                SELECT ?,? WHERE NOT EXISTS (SELECT 1 FROM overnight_automation_job WHERE key GLOB ?)""",
                       (key, json.dumps(value), f'{day}|HOLDING|*'))
