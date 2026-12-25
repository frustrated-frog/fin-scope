"""Register a fixed momentum comparison and read the next twenty sessions without writing to any account."""

import json
import zlib
from argparse import ArgumentParser
from datetime import date, datetime, time, timedelta
from hashlib import sha256
from pathlib import Path

from ..forecast import calendar_update
from ..forecast.trading_calendar import next_session, previous_session
from . import cross_experiment_archive as archive
from . import momentum_selection
from . import momentum_trial as trial
from .cross_execution import ArchivedTape
from .engine import SHANGHAI, Rule
from .existing_strategy_forward import MOMENTUM_KEY

HORIZON = 20
MAX_HISTORY = 48 * 90


def path(database, *, selection=False):
    protocol = momentum_selection.PROTOCOL if selection else trial.PROTOCOL
    return database.parent / "momentum-trials" / f"{protocol}.json"


def _account(db, *, selection=False):
    row = db.execute(
        """SELECT v.id, a.started, v.spec, p.spec FROM paper_version v
           JOIN paper_account a ON a.id=v.id
           JOIN paper_version p ON p.id=v.spec->>'$.parent'
           WHERE v.fingerprint=?""",
        (MOMENTUM_KEY,),
    ).fetchone()
    if not row:
        raise ValueError("缺少最短持有账户或原规则")
    version, started, raw, parent = row
    spec, reference = json.loads(raw), json.loads(parent)
    hold = Rule.model_validate(spec["rule"])
    original = Rule.model_validate(reference["rule"])
    if (
        spec["parent"] != 1
        or spec["capital"] != reference["capital"]
        or spec["codes"] != reference["codes"]
        or hold.minimumHoldSessions != 2
        or original.minimumHoldSessions is not None
        or hold.model_dump(exclude={"name", "minimumHoldSessions"})
        != original.model_dump(exclude={"name", "minimumHoldSessions"})
    ):
        raise ValueError("动量账户与原规则的名单、本金或评分不匹配")
    return spec, {
        "protocol": momentum_selection.PROTOCOL if selection else trial.PROTOCOL,
        "version": version,
        "started": started,
        "rules": archive.digest([spec, reference["rule"]]),
        "sessions": HORIZON,
    }


def _schedule(base):
    days = []
    day = date.fromisoformat(base)
    for _ in range(HORIZON):
        day = next_session(day)
        if not day:
            raise ValueError("已核验的交易日历不足以覆盖观察期")
        days.append(str(day))
    return days


def _rows(db, version, after, end, limit):
    rows = db.execute(
        """SELECT p.at, p.point, x.payload FROM paper_point p
           LEFT JOIN paper_decision_input x ON x.id=p.id AND x.at=p.at
           WHERE p.id=? AND p.at>? AND p.at<=? ORDER BY p.at LIMIT ?""",
        (version, after, end, limit + 1),
    ).fetchall()
    if len(rows) > limit:
        raise ValueError("快照数量超过复验区间上限")
    return rows


def last_close(now):
    day = previous_session(now.date() + timedelta(days=int(now.time() >= time(15))))
    if not day:
        raise ValueError("无法确认最近收盘日")
    return str(day)


def _validate(saved):
    result = saved["result"]
    created = datetime.fromisoformat(saved["createdAt"])
    days = result["schedule"]
    base = result["base"]
    if (
        created.tzinfo is None
        or days != _schedule(base)
        or created < datetime.fromisoformat(result["lastAt"])
        or created >= datetime.combine(date.fromisoformat(days[0]), time(9, 30), SHANGHAI)
    ):
        raise ValueError("动量复验登记时刻或观察日程不符")


def input_digest(rows):
    if any(not payload for _, _, payload in rows):
        raise ValueError("缺少动量复验的决策快照")
    return archive.digest([(at, raw, sha256(payload).hexdigest()) for at, raw, payload in rows])


def _periods(spec, rows, previous, first, *, audit, selection):
    if selection:
        return [momentum_selection.study(spec, rows, previous, first, audit=audit)]
    curves = trial.replay(spec, rows, previous, audit=audit)
    return trial.summarize(curves, spec["capital"], first)


def register(database, *, selection=False):
    destination = path(database, selection=selection)
    now = datetime.now(SHANGHAI)
    with ArchivedTape.read(database) as db:
        db.execute("BEGIN")
        spec, identity = _account(db, selection=selection)
        existing = archive.read(destination, identity)
        if existing:
            _validate(existing)
            return existing
        base = last_close(now)
        last = datetime.combine(date.fromisoformat(base), time(15), SHANGHAI).isoformat()
        rows = _rows(db, identity["version"], identity["started"], last, MAX_HISTORY)
        if not rows or rows[-1][0] != last:
            raise ValueError("请在最近交易日完成收盘估值后登记")
    history = _periods(spec, rows, identity["started"], rows[0][0][:10], audit=True, selection=selection)
    result = {
        "base": base,
        "lastAt": last,
        "schedule": _schedule(base),
        "inputDigest": input_digest(rows),
        "history": history,
    }
    created = datetime.now(SHANGHAI)
    _validate({"createdAt": created.isoformat(), "result": result})
    return archive.publish(destination, identity, created, result)


def historical_rows(db, version, saved):
    return _rows(db, version, saved["identity"]["started"], saved["result"]["lastAt"], MAX_HISTORY)


def observation_rows(db, version, result, end):
    days = result["schedule"]
    due = [day for day in days if day <= end]
    if not due:
        return due, []
    last = datetime.combine(date.fromisoformat(due[-1]), time(15), SHANGHAI).isoformat()
    rows = _rows(db, version, result["lastAt"], last, len(due) * len(trial.CLOCKS))
    if not rows or rows[-1][0] != last:
        return due, []
    return due, rows


def _observe(db, spec, version, result, end, *, selection=False):
    due, rows = observation_rows(db, version, result, end)
    if not due:
        return {"elapsed": 0, "periods": [], "reason": "等待登记后的首个收盘"}
    if not rows:
        return {"elapsed": len(due), "periods": [], "reason": f"缺少 {due[-1]} 收盘，不能用其他日期替代"}
    periods = _periods(spec, rows, result["lastAt"], due[0], audit=False, selection=selection)
    return {"elapsed": len(due), "periods": periods}


def registration(db, database, version, day, now, *, selection):
    spec, identity = _account(db, selection=selection)
    if version != identity["version"]:
        raise ValueError("请核对最短持有账户编号")
    saved = archive.read(path(database, selection=selection), identity)
    if not saved:
        return spec, {"reason": "尚未登记动量选股复验" if selection else "尚未登记动量复验"}
    _validate(saved)
    created = datetime.fromisoformat(saved["createdAt"])
    if created > now or (day and date.fromisoformat(day) < created.date()):
        return spec, {"reason": "所选日期尚未登记动量复验"}
    return spec, saved


def report(database, version, day, now, *, selection=False):
    """All GET-like calls are read only, including when no registration exists."""
    with ArchivedTape.read(database) as db:
        db.execute("BEGIN")
        spec, saved = registration(db, database, version, day, now, selection=selection)
        if "reason" in saved:
            return saved
        result = saved["result"]
        cutoff = last_close(now)
        try:
            observation = _observe(db, spec, version, result, min(day or cutoff, cutoff), selection=selection)
        except (ValueError, TypeError, KeyError, IndexError, zlib.error):
            observation = {"periods": [], "reason": "登记后快照或成交记录未通过核对，暂停计算"}
    return {
        "version": version,
        "capital": spec["capital"],
        "symbols": len(spec["codes"]),
        "createdAt": saved["createdAt"],
        "fingerprint": saved["digest"],
        "history": result["history"],
        "schedule": result["schedule"],
        "observation": observation,
    }


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--register", action="store_true")
    parser.add_argument("--selection", action="store_true", help="独立检验入场排序和选股质量")
    parser.add_argument("--date", type=date.fromisoformat)
    args = parser.parse_args()
    calendar_update.restore(args.data_dir)
    database = args.data_dir / "paper-trading.db"
    if args.register:
        if args.date:
            parser.error("不能回填登记时间")
        register(database, selection=args.selection)
    with ArchivedTape.read(database) as db:
        _, identity = _account(db)
    print(
        json.dumps(
            report(
                database,
                identity["version"],
                str(args.date) if args.date else None,
                datetime.now(SHANGHAI),
                selection=args.selection,
            ),
            ensure_ascii=False,
            allow_nan=False,
        )
    )
