"""Bounded, single-session public distribution lookup. Only the offline collector calls this worker."""
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
import json
import os
import re
import socket
import subprocess
import sys
import time

from . import baostock_session as session

FIELDS = ("code", "dividPlanDate", "dividRegistDate", "dividOperateDate", "dividPayDate",
          "dividCashPsBeforeTax", "dividStocksPs", "dividReserveToStockPs", "dividCashStock")
MAX_QUERIES = 512
INTERRUPTED, NETWORK = 2, 3
# The anonymous session may expire between queries. Login refusals/limits are never retried.
RECOVERABLE = {"10001001", *(str(10002000 + i) for i in range(1, 9))}


class InterruptedBatch(ValueError):
    def __init__(self, completed, failed, *, retryable=False, reason="UNKNOWN"):
        super().__init__(f"{failed} 派息查询未完成（{reason}），未封存最终结果")
        self.reason = reason
        self.completed = completed
        self.retryable = retryable


def validate(keys):
    if (not 1 <= len(keys) <= MAX_QUERIES or len(set(keys)) != len(keys)
            or not all(re.fullmatch(r"(?:sh\.6\d{5}|sz\.[03]\d{5})/20\d\d", key) for key in keys)):
        raise ValueError("分红查询代码、年度或数量错误")


def checked(key, rows):
    code, year = key.split("/")
    if not isinstance(rows, list) or len(rows) > 20:
        raise ValueError("分红条目数量异常")
    for row in rows:
        if (row["code"] != code or str(date.fromisoformat(row["dividOperateDate"]).year) != year
                or any(not isinstance(row[k], str) or len(row[k]) > 256 for k in FIELDS)):
            raise ValueError("分红记录错期或字段错误")
    return rows


def query(sdk, key):
    code, year = key.split("/")
    reply = sdk.query_dividend_data(code, year=year, yearType="operate")
    rows = []
    while reply.error_code == "0" and reply.next():
        row = dict(zip(reply.fields, reply.get_row_data(), strict=True))
        rows.append({k: row[k] for k in FIELDS})
        if len(rows) > 20:
            raise ValueError("分红记录超限")
    if reply.error_code == "10001011":
        raise SystemExit(session.DENIED_EXIT)
    if reply.error_code in RECOVERABLE:
        raise ConnectionError("派息来源连接或会话中断")
    if reply.error_code != "0":
        raise ValueError(str(reply.error_code))
    if not set(FIELDS).issubset(reply.fields):
        raise ValueError("SCHEMA")
    return checked(key, rows)


def download(keys):
    validate(keys)
    import baostock as sdk

    socket.setdefaulttimeout(8)
    with open(os.devnull, "w") as quiet, redirect_stdout(quiet), redirect_stderr(quiet):
        session.login(sdk)
        try:
            data = {}
            for key in keys:
                if data:
                    time.sleep(.4)
                try:
                    data[key] = query(sdk, key)
                except OSError:
                    raise InterruptedBatch(data, key, retryable=True) from None
                except (ValueError, KeyError, TypeError, RuntimeError, IndexError) as exc:
                    reason = str(exc) if re.fullmatch(r"1[0-9]{7}|SCHEMA", str(exc)) else type(exc).__name__
                    raise InterruptedBatch(data, key, reason=reason) from None
            return data
        finally:
            sdk.logout()


def fetch(keys):
    validate(keys)
    session.check_access()
    try:
        child = subprocess.run([sys.executable, "-B", "-m", "finscope_market_data.providers.baostock_payments"],
                               input=json.dumps(keys), text=True, capture_output=True, timeout=900, check=False)
    except subprocess.TimeoutExpired:
        raise ValueError("查询派息日超时，未封存不完整结果") from None
    session.check_access(child.returncode)
    if child.returncode not in (0, INTERRUPTED, NETWORK) or len(child.stdout) > 4 * 1024**2:
        raise ValueError("派息日查询中断，未封存不完整结果")
    data = json.loads(child.stdout)
    if not isinstance(data, dict) or list(data) != keys[:len(data)] or len(data) > len(keys):
        raise ValueError("分红查询批次错位")
    rows = {key: checked(key, group) for key, group in data.items()}
    if child.returncode in (INTERRUPTED, NETWORK) and len(rows) < len(keys):
        reason = child.stderr.strip()
        label = reason if re.fullmatch(r"1[0-9]{7}|[A-Za-z]{1,16}", reason) else "UNKNOWN"
        raise InterruptedBatch(rows, keys[len(rows)], retryable=child.returncode == NETWORK, reason=label)
    if child.returncode or len(rows) != len(keys):
        raise ValueError("分红查询批次不完整")
    return rows


if __name__ == "__main__":
    try:
        print(json.dumps(download(json.loads(sys.stdin.read(16384))), allow_nan=False))
    except InterruptedBatch as exc:
        print(json.dumps(exc.completed, allow_nan=False))
        print(exc.reason, file=sys.stderr)
        sys.exit(NETWORK if exc.retryable else INTERRUPTED)
    except Exception:
        sys.exit(1)
