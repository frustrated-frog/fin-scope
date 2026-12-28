"""Read-only availability checks outside the frozen scoring and capture methods."""
import argparse
from contextlib import closing
from datetime import date, datetime, time
import json
from pathlib import Path
import sqlite3

from ..forecast import calendar_update
from ..forecast.trading_calendar import next_session
from ..providers.base import ProviderError
from . import archive, forward, forward_inputs as inputs, market, starts

VERSION = "forward-preflight-v1"
RECENT = 20
MIN_VALUES = 3500  # Same coverage check as market.valuations.
INVALID = (ValueError, OSError, TypeError, KeyError, IndexError, OverflowError, sqlite3.Error, ProviderError)


def quote_state(root, day):
    name = day.replace("-", "") + ".zip"
    pools = (("archived", root / archive.FOLDER / "batches"), ("cached", root / "paper-cross-daily-packages"))
    for key, folder in pools:
        path = folder / name
        if folder.is_symlink() or path.is_symlink():
            return "invalid"
        if path.exists():
            if not path.is_file() or not 0 < path.stat().st_size <= archive.TdxDailyPackageService.max_download_bytes:
                return "invalid"
            return key
    return "missing"


def valuation_log(path, days):
    """Check only already closed sessions. Partition timestamps describe local import, not vendor publication."""
    if not days:
        return {}
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("估值库路径无效")
    if not path.exists():
        return {}
    slots = ",".join("?" for _ in days)
    query = f"""SELECT p.day, p.fetched, p.n, (SELECT count(*) FROM valuation v WHERE v.day=p.day)
                  FROM partition_log p WHERE p.kind='valuation' AND p.day IN ({slots})"""
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=.5)) as db:
        return {day: (stamp, count, actual) for day, stamp, count, actual in db.execute(query, days)}


def valuation(day, entry, at):
    session = date.fromisoformat(day)
    following = next_session(session)
    if following is None:
        raise ValueError("缺少下个已核验交易日")
    opening = datetime.combine(session, time(15), archive.ZONE)
    cutoff = datetime.combine(following, time(9, 15), archive.ZONE)
    result = dict(day=day, cutoff=cutoff.isoformat(), state="MISSING", rows=0, fetched=None)
    if at < opening:
        return dict(result, state="WAIT_CLOSE")
    if entry is None:
        return dict(result, state="WAIT_INPUT" if at < cutoff else "MISSING")
    stamp, expected, rows = entry
    result["rows"] = rows
    try:
        if not isinstance(stamp, str) or len(stamp) < 16:
            return dict(result, state="INVALID")
        fetched = datetime.fromisoformat(stamp)
        if fetched.tzinfo is None:
            fetched = fetched.replace(tzinfo=archive.ZONE)
        result["fetched"] = fetched.astimezone(archive.ZONE).isoformat()
    except (TypeError, ValueError, OverflowError):
        return dict(result, state="INVALID")
    if expected != rows or rows < MIN_VALUES or fetched > at or fetched < opening:
        return dict(result, state="INVALID")
    return dict(result, state="ON_TIME" if fetched < cutoff else "LATE")


def inspect(root, status):
    upcoming = status["upcoming"]
    if not upcoming:
        return None
    day = date.fromisoformat(upcoming["day"])
    opening, cutoff = inputs.window(day)
    at = inputs.now()
    if (not status["digest"] or (opening.isoformat(), cutoff.isoformat()) != (upcoming["start"], upcoming["cutoff"])
            or at >= cutoff or (root / archive.FOLDER).is_symlink()):
        raise ValueError("前向窗口已变化或研究目录无效")
    days = inputs.warm_days(day)
    closed = [d for d in days if datetime.combine(date.fromisoformat(d), time(15), archive.ZONE) <= at]
    quotes = dict(archived=0, cached=[], missing=[], invalid=[], waiting=list(days[len(closed):]))
    for d in closed:
        key = quote_state(root, d)
        if key == "archived":
            quotes["archived"] += 1
        else:
            quotes[key].append(d)
    recent = closed[-RECENT:]
    local = valuation_log(root / archive.DB_NAME, recent)
    # The registered collector reads the study archive first, then the shared local cache.
    target = str(day)
    frozen = valuation_log(root / archive.FOLDER / archive.DB_NAME, [target] if at >= opening else [])
    entry = frozen.get(target, local.get(target))
    source = "archive" if target in frozen else "cache" if target in local else None
    value = dict(valuation(target, entry, at), source=source)
    return dict(version=VERSION, registration=status["digest"], day=target, checkedAt=at.isoformat(),
                first=days[0], quotes=quotes, valuation=value, recent=[valuation(d, local.get(d), at) for d in recent])


def decode(root, info):
    """Decode uninterrupted archived spans. Exercise the registered score path only inside its window."""
    quotes, value = info["quotes"], info["valuation"]
    day = date.fromisoformat(info["day"])
    days = inputs.warm_days(day)
    gaps = set(quotes["cached"] + quotes["missing"] + quotes["invalid"] + quotes["waiting"])
    if not gaps and value["source"] == "archive" and value["state"] == "ON_TIME":
        if inputs.slot(inputs.now()) != day:
            raise ValueError("已离开当前留样窗口")
        tape = inputs.closing_tape(root, day, download=False)
        i = len(days) - 1
        proof = inputs.snapshot(tape, i, starts.monthly_scores(tape, i))
        if inputs.slot(inputs.now()) != day:
            raise ValueError("核查期间已离开留样窗口")
        return dict(state="SCORES_CHECKED", decoded=len(days), eligible=proof["eligible"])
    checked = 0
    span = []
    for current in (*days, None):
        if current and current not in gaps:
            span.append(current)
        elif span:
            market.prices(root, tuple(span))
            checked += len(span)
            span.clear()
    return dict(state="QUOTES_ONLY", decoded=checked)


def preview(root, status):
    if not status.get("upcoming"):
        return status
    try:
        return dict(status, preflight=inspect(root, status))
    except INVALID:
        return dict(status, preflightError="输入检查暂不可用，前向登记与留样记录保留")


def main():
    cli = argparse.ArgumentParser(description="只读检查前向留样输入，不采集、不留样、不创建账户")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--decode", action="store_true", help="解码已归档行情，条件齐备时试算月末分数")
    args = cli.parse_args()
    root = args.root
    calendar_update.restore(root)
    status = forward.report(root, forward.load_baseline(root))
    if not status or not status["upcoming"]:
        cli.error("缺少登记或尚无已核验的下次留样窗口")
    try:
        info = inspect(root, status)
        if args.decode:
            info["check"] = decode(root, info)
    except INVALID as exc:
        cli.error(f"行情、估值或窗口检查失败，未留样 ({type(exc).__name__})")
    print(json.dumps(info, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
