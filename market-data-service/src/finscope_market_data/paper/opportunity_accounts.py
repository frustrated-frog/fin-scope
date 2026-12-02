"""Independent releases, account control and exclusion of superseded frozen instructions."""

from contextlib import closing, contextmanager
from datetime import datetime
import json
import sqlite3
from .engine import new_book
from ..forecast.trading_calendar import next_session

SCHEMA = """CREATE TABLE IF NOT EXISTS opportunity_control
(account TEXT PRIMARY KEY,state TEXT NOT NULL,changed TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS opportunity_control_log
(id INTEGER PRIMARY KEY,account TEXT NOT NULL,state TEXT NOT NULL,changed TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS opportunity_successor
(family TEXT PRIMARY KEY, release TEXT NOT NULL, first TEXT NOT NULL, ledger TEXT NOT NULL,revision INTEGER NOT NULL DEFAULT 0);"""


def init(root):
    with closing(sqlite3.connect(root / "paper-trading.db", timeout=15)) as db:
        db.executescript(SCHEMA)


@contextmanager
def transaction(root):
    init(root)
    with closing(sqlite3.connect(root / "paper-trading.db", timeout=15)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        yield db


def control_state(root):
    init(root)
    with closing(sqlite3.connect(root / "paper-trading.db")) as db:
        return {
            k: dict(state=s, changed=t)
            for k, s, t in db.execute("SELECT * FROM opportunity_control")
        }


def successor(root, family):
    init(root)
    with closing(sqlite3.connect(root / "paper-trading.db")) as db:
        row = db.execute(
            "SELECT ledger,first,release,revision FROM opportunity_successor WHERE family=?",
            (family,),
        ).fetchone()
        return (
            dict(**json.loads(row[0]), first=row[1], release=row[2], revision=row[3])
            if row
            else None
        )


def start_release(root, family, now, *, replace_account=None):
    if family not in ("A03", "A06", "A07"):
        raise ValueError("无此独立版本")
    day = next_session(now.date())
    if not day:
        raise ValueError("等待可核验的交易日历")
    from .releases.manifest import verify_v2

    digest = verify_v2()
    with transaction(root) as db:
        if replace_account:
            if (
                replace_account
                not in {"A03/fixed", "A03/managed", "A06/rev2", "A07/event"}
                or replace_account.split("/")[0] != family
            ):
                raise ValueError("只允许同一策略家族切换版本")
            row = db.execute(
                "SELECT state FROM opportunity_control WHERE account=?",
                (family + "/v2",),
            ).fetchone()
            if row and row[0] != "RUNNING":
                raise ValueError("后续账户已经暂停或停止")
            row = db.execute(
                "SELECT state FROM opportunity_control WHERE account=?",
                (replace_account,),
            ).fetchone()
            if row and row[0] == "STOPPED":
                raise ValueError("已停止的原账户不可切换")
            values = (replace_account, "PAUSED", now.isoformat())
            db.execute(
                "INSERT OR REPLACE INTO opportunity_control VALUES(?,?,?)", values
            )
            db.execute(
                "INSERT INTO opportunity_control_log(account,state,changed) VALUES(?,?,?)",
                (replace_account, "SWITCH:" + family + "@2", now.isoformat()),
            )
        db.execute(
            "INSERT OR IGNORE INTO opportunity_successor(family,release,first,ledger) VALUES(?,?,?,?)",
            (
                family,
                family + "@2",
                str(day),
                json.dumps(
                    dict(
                        digest=digest,
                        book=new_book(10000),
                        curve=[],
                        plans={},
                        pending=[],
                        events=[],
                    )
                ),
            ),
        )
    return dict(id=family + "/v2", first=successor(root, family)["first"])


def change(root, account, state, now):
    if state not in ("RUNNING", "PAUSED", "STOPPED"):
        raise ValueError("未知生命周期操作")
    with transaction(root) as db:
        r = db.execute(
            "SELECT state FROM opportunity_control WHERE account=?", (account,)
        ).fetchone()
        old = r[0] if r else "RUNNING"
        if old == state:
            return
        if old == "STOPPED" or (state == "RUNNING" and old != "PAUSED"):
            raise ValueError("已停止的账户不能再次启动")
        data = (account, state, now.isoformat())
        db.execute("INSERT OR REPLACE INTO opportunity_control VALUES(?,?,?)", data)
        db.execute(
            "INSERT INTO opportunity_control_log(account,state,changed) VALUES(?,?,?)",
            data,
        )


def blocked(db, account, frozen):
    row = db.execute(
        "SELECT state,changed FROM opportunity_control WHERE account=?", (account,)
    ).fetchone()
    if not row:
        return None
    if row[0] != "RUNNING":
        return "账户已暂停" if row[0] == "PAUSED" else "账户已停止"
    if not frozen or datetime.fromisoformat(frozen).replace(
        tzinfo=None
    ) < datetime.fromisoformat(row[1]).replace(tzinfo=None):
        return "原委托已随暂停撤销，等待恢复后的新决策"
    return None


def filter_block(db, account, frozen, block):
    reason = blocked(db, account, frozen)
    return dict(block, orders=[]) if reason else block, [
        dict(o, action="未成交", reason=reason) for o in block["orders"]
    ] if reason else []
