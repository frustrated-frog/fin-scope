from datetime import datetime
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from finscope_market_data.long_horizon import payment_source as inputs
from finscope_market_data.providers import baostock_payments as source
from finscope_market_data.providers.base import ProviderError

KEY = "sh.600000/2023"


def row(**extra):
    values = dict.fromkeys(source.FIELDS, "")
    values.update(code="sh.600000", dividOperateDate="2023-07-03", dividCashPsBeforeTax="0.1")
    return dict(values, **extra)


@pytest.mark.parametrize("keys", [[], [KEY, KEY], ["sh.000001/2024"], ["sz.600001/2022"], ["sh.600000/22"],
                                   [f"sz.{i:06d}/2024" for i in range(513)]])
def test_invalid_scope_never_opens_a_session(keys, monkeypatch):
    monkeypatch.setattr(source.subprocess, "run", lambda *a, **kw: pytest.fail("unexpected network"))
    with pytest.raises(ValueError):
        source.fetch(keys)


def test_single_session_preserves_empty_results_but_refuses_bad_rows(monkeypatch):
    reply = SimpleNamespace(error_code="0", fields=list(source.FIELDS), next=Mock(side_effect=[True, False, False]),
                            get_row_data=lambda: list(row().values()))
    sdk = SimpleNamespace(query_dividend_data=Mock(return_value=reply))
    assert source.query(sdk, KEY) == [row()]
    assert source.query(sdk, KEY) == []
    sdk.query_dividend_data.assert_called_with("sh.600000", year="2023", yearType="operate")
    reply.error_code = "7"
    with pytest.raises(ValueError):
        source.query(sdk, KEY)
    reply.error_code = "10001011"
    with pytest.raises(SystemExit) as exc:
        source.query(sdk, KEY)
    assert exc.value.code == source.session.DENIED_EXIT
    for bad in ([row(code="sz.000001")], [row(dividOperateDate="2022-08-01")], [row()] * 21):
        with pytest.raises(ValueError):
            source.checked(KEY, bad)


def test_missing_year_and_denied_response_are_not_saved_as_empty(monkeypatch):
    fake = SimpleNamespace(returncode=0, stdout="{}")
    monkeypatch.setattr(source.subprocess, "run", lambda *a, **kw: fake)
    monkeypatch.setattr(source.session, "_retry_at", 0)
    with pytest.raises(ValueError):
        source.fetch([KEY])
    fake.stdout = json.dumps({KEY: []})
    assert source.fetch([KEY]) == {KEY: []}
    fake.returncode = source.session.DENIED_EXIT
    with pytest.raises(ProviderError):
        source.fetch([KEY])
    assert source.session.cooling_down()


def test_explicit_collection_only_and_revision_rejection(tmp_path, monkeypatch):
    monkeypatch.setattr(inputs, "universe", lambda root: [("2023-07-03", "600000"), ("2023-08-14", "600000")])
    fetch = Mock(return_value={KEY: [row()]})
    monkeypatch.setattr(source, "fetch", fetch)
    with pytest.raises(ValueError, match="自动联网"):
        inputs.read(tmp_path)
    fetch.assert_not_called()
    result = inputs.read(tmp_path, collect=True)
    assert not (tmp_path / "overnight-research.db").exists()
    assert inputs.read(tmp_path) == inputs.read(tmp_path, collect=True) == result
    fetch.assert_called_once_with([KEY])
    path = inputs.folder(tmp_path) / "dividends.json"
    path.write_text(path.read_text().replace("2023-07-03", "2023-07-05"))
    with pytest.raises(ValueError):
        inputs.read(tmp_path, collect=True)
    assert fetch.call_count == 1


def test_offline_collector_honors_source_refusal_without_mutating_automation_store(tmp_path, monkeypatch):
    monkeypatch.setattr(source.session, "_retry_at", 0)
    now = datetime.now(inputs.archive.ZONE).replace(tzinfo=None)
    path = tmp_path / "overnight-research.db"
    db = sqlite3.connect(path)
    with db:
        db.execute("create table overnight_automation_job (key text, payload text)")
        db.execute("insert into overnight_automation_job values (?, ?)", (f"{now.date()}|HISTORY|1",
                   json.dumps(dict(phase="HISTORY", status="FAILED", finishedAt=now.isoformat(),
                                   errorType=source.session.DENIED_ERROR))))
    db.close()
    before = path.read_bytes()
    with pytest.raises(ProviderError):
        inputs.guard(tmp_path)
    assert path.read_bytes() == before


def test_interrupted_worker_returns_only_a_verified_prefix(monkeypatch):
    batch = [KEY, "sz.000001/2023"]
    fake = SimpleNamespace(returncode=source.NETWORK, stderr="", stdout=json.dumps({KEY: [row()]}))
    monkeypatch.setattr(source.subprocess, "run", lambda *a, **kw: fake)
    with pytest.raises(source.InterruptedBatch) as exc:
        source.fetch(batch)
    assert exc.value.retryable and exc.value.completed == {KEY: [row()]}
    fake.stdout = json.dumps({batch[1]: []})
    with pytest.raises(ValueError, match="错位"):
        source.fetch(batch)
    for status in ("10002007", "10001001"):
        sdk = SimpleNamespace(query_dividend_data=lambda *a, **kw: SimpleNamespace(error_code=status))
        with pytest.raises(ConnectionError):
            source.query(sdk, KEY)
    sdk = SimpleNamespace(query_dividend_data=lambda *a, **kw: SimpleNamespace(error_code="10001005"))
    with pytest.raises(ValueError):
        source.query(sdk, KEY)


def test_resume_skips_completed_years_and_bounds_network_retries(monkeypatch, tmp_path):
    other = "sz.000001/2023"
    batch = [KEY, other]
    monkeypatch.setattr(inputs.time, "sleep", Mock())
    failure = source.InterruptedBatch({}, other, retryable=True)
    fetch = Mock(side_effect=[source.InterruptedBatch({KEY: []}, other, retryable=True), failure, failure, failure])
    monkeypatch.setattr(source, "fetch", fetch)
    with pytest.raises(source.InterruptedBatch):
        inputs.acquire(tmp_path, dict(version=1), batch)
    assert [call.args[0] for call in fetch.call_args_list] == [batch, [other], [other], [other]]
    fetch = Mock(return_value={other: []})
    monkeypatch.setattr(source, "fetch", fetch)
    assert inputs.acquire(tmp_path, dict(version=1), batch) == {KEY: [], other: []}
    fetch.assert_called_once_with([other])
    with pytest.raises(ValueError):
        inputs.acquire(tmp_path, dict(version=2), batch)
    assert fetch.call_count == 1


def test_data_failures_are_not_automatically_retried(monkeypatch, tmp_path):
    fetch = Mock(side_effect=source.InterruptedBatch({}, KEY))
    monkeypatch.setattr(source, "fetch", fetch)
    with pytest.raises(source.InterruptedBatch):
        inputs.acquire(tmp_path, {}, [KEY])
    fetch.assert_called_once()
