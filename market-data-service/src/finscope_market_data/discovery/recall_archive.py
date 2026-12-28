"""Immutable daily discovery evidence and read-only cache outcome snapshots."""
from __future__ import annotations

import hashlib
import json
from contextlib import closing
from datetime import date, datetime
from math import isfinite
from pathlib import Path
import re
import sqlite3

from finscope_market_data.discovery.recall import evaluate_recall
from finscope_market_data.discovery.evidence_io import freeze_json, freeze_text
from finscope_market_data.discovery.schemas import DiscoveryReport
from finscope_market_data.discovery.trading_scope import TradingScopePolicy

_PAGE_SIZE = 32
_MAX_ARCHIVE_BYTES = 16 * 1024 * 1024


def load_outcome_inputs(path: Path, signal_date: str, as_of: str):
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        # Older archives have no daily revision. data_version is comparable on this connection only.
        versioned = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='daily_bar_revision'").fetchone()
        revision_sql = 'SELECT revision FROM daily_bar_revision WHERE id=1' if versioned else 'PRAGMA data_version'
        for _ in range(2):
            inputs = _read_revision(db, revision_sql, signal_date, as_of)
            if inputs is not None:
                return inputs
    raise RuntimeError('复核期间日线多次更新，未保存跨版本的漏选评测')


def _read_revision(db, revision_sql, signal_date, as_of):
    histories, calendar = {}, []
    revision, cursor = None, ''
    scope = TradingScopePolicy()
    while True:
        # Keep the version and page in one snapshot. Release the read lock before parsing JSON.
        with db:
            db.execute('BEGIN')
            current = db.execute(revision_sql).fetchone()
            if not current or current[0] is None:
                raise RuntimeError('日线版本缺失，无法核对漏选评测输入')
            if revision is not None and current != revision:
                return None
            revision = current
            page = db.execute("""SELECT symbol_key,payload_json FROM market_data_snapshot
                WHERE capability='DAILY_BARS' AND symbol_key>? ORDER BY symbol_key LIMIT ?""",
                (cursor, _PAGE_SIZE)).fetchall()
        for key, payload in page:
            rows = json.loads(payload).get('data') or []
            if key == 'SH:000300':
                calendar = [x['trade_date'] for x in rows if x['trade_date'] <= as_of]
            code = key.split(':')[-1]
            decision = scope.classify(code)
            if decision.allowed and key.split(':')[0] == decision.market:
                histories[code] = [x for x in rows if signal_date <= x['trade_date'] <= as_of]
        if len(page) < _PAGE_SIZE:
            return {'histories': histories, 'calendar': calendar}
        cursor = page[-1][0]


class DiscoveryRecallArchive:
    def __init__(self, directory: Path, snapshots: Path):
        self.directory = directory
        self.snapshots = snapshots

    def update(self, report: dict):
        self.directory.mkdir(parents=True, exist_ok=True)
        # Freeze once per date. Later retries cannot rewrite the originally observed list.
        path = self.directory / f"{report['as_of_date']}.json"
        frozen = {key: value for key, value in report.items() if key != 'recall_evaluations'}
        freeze_json(path, frozen)
        previous = sorted(p for p in self.directory.glob('????-??-??.json')
                          if p.stem < report['as_of_date'])[-5:]
        if not previous:
            return []
        inputs = load_outcome_inputs(self.snapshots, previous[0].stem, report['as_of_date'])
        encoded = json.dumps(inputs, sort_keys=True, ensure_ascii=False)
        input_hash = hashlib.sha256(encoded.encode()).hexdigest()
        outcome_path = self.directory / f'outcomes-{input_hash}.json'
        freeze_text(outcome_path, encoded)
        results = []
        for previous_path in previous:
            original = json.loads(previous_path.read_text())
            result = evaluate_recall(original, inputs['histories'], inputs['calendar'], report['as_of_date'])
            result['input_fingerprint'] = input_hash
            result['report_fingerprint'] = hashlib.sha256(previous_path.read_bytes()).hexdigest()
            # Preserve full observations locally; send a bounded summary through the UI.
            output = self.directory / f"evaluation-{previous_path.stem}-{input_hash}.json"
            freeze_json(output, result)
            results.append({key: value for key, value in result.items()
                            if key not in {'observations', 'missing_codes'}})
        return results


def load_archive_summary(directory: Path, day: date) -> dict:
    """Inspect the first report for this date, without serving candidates or running discovery."""
    as_of = day.isoformat()
    try:
        with (directory / f'{as_of}.json').open('rb') as stream:
            raw = stream.read(_MAX_ARCHIVE_BYTES + 1)
    except FileNotFoundError:
        return {'status': 'MISSING', 'asOfDate': as_of}
    invalid = {'status': 'INVALID', 'asOfDate': as_of}
    if len(raw) > _MAX_ARCHIVE_BYTES:
        return invalid
    try:
        report = DiscoveryReport.model_validate_json(raw, strict=True)
        datetime.fromisoformat(report.retrieved_at)
    except ValueError:
        return invalid
    if ('schema_version' not in report.model_fields_set or report.schema_version != '1.0.0'
            or report.as_of_date != as_of or 'T' not in report.retrieved_at
            or not re.fullmatch(r'[0-9a-f]{64}', report.data_fingerprint)
            or not re.fullmatch(r'[a-z0-9][a-z0-9._-]{0,63}', report.policy_version)
            or not isfinite(report.budget) or report.budget <= 0 or not _consistent_funnel(report)):
        return invalid
    return {'status': 'AVAILABLE', 'asOfDate': as_of, 'retrievedAt': report.retrieved_at,
            'policyVersion': report.policy_version, 'budget': report.budget,
            'quantifiedCount': report.funnel.quantified_count, 'deepReviewCount': len(report.deep_evidence),
            'finalCount': len(report.final_candidates)}


def _consistent_funnel(report: DiscoveryReport) -> bool:
    funnel = report.funnel
    required = {'constituent_count', 'admitted_count', 'quantified_count', 'deep_review_count', 'final_count'}
    if not required <= funnel.model_fields_set:
        return False
    admitted = {row.code for row in report.candidates if row.admitted}
    ranked = {row.code for row in report.candidates if row.lightweight_rank is not None}
    deep = {row.code for row in report.deep_evidence}
    final = {row.code for row in report.final_candidates}
    return (len({row.code for row in report.candidates}) == len(report.candidates) == funnel.constituent_count
            and len(admitted) == funnel.admitted_count == funnel.quantified_count
            and admitted == ranked and final <= deep <= admitted
            and len(deep) == len(report.deep_evidence) == funnel.deep_review_count
            and len(final) == len(report.final_candidates) == funnel.final_count)
