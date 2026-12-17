"""Small recovery journal for the full-market daily opening. No order or book mutations."""

import json
from datetime import datetime, time, timedelta
from enum import StrEnum

from ..models import MinutePriceBar
from .engine import SHANGHAI, valid_bar
from .opening_feed import record_attempts

SCHEMA = """
CREATE TABLE IF NOT EXISTS paper_cross_opening (
    day TEXT NOT NULL, account INTEGER NOT NULL, frozen TEXT NOT NULL, codes TEXT NOT NULL,
    first_poll TEXT, last_poll TEXT, rounds INTEGER NOT NULL DEFAULT 0, phase TEXT NOT NULL,
    finished TEXT, rights_pending INTEGER NOT NULL DEFAULT 0, missing TEXT,
    PRIMARY KEY(day, account)
);
CREATE INDEX IF NOT EXISTS paper_cross_opening_account ON paper_cross_opening(account, day);
CREATE TABLE IF NOT EXISTS paper_cross_open_quote (
    day TEXT NOT NULL, code TEXT NOT NULL, recorded TEXT NOT NULL, attempts TEXT NOT NULL, bar TEXT,
    PRIMARY KEY(day, code)
);
"""


class Phase(StrEnum):
    PLANNED = "PLANNED"
    FETCHING = "FETCHING"
    WAITING = "WAITING"
    VERIFYING = "VERIFYING"
    LATE_WRITE = "LATE_WRITE"
    MATCHED = "MATCHED"
    CONFLICT = "CONFLICT"
    ERROR = "ERROR"


def register(db, plans, stamp, *, polling):
    for row, book, codes in plans:
        plan = book["crossPlan"]
        keys = (plan["day"], row["id"])
        encoded = json.dumps(sorted(codes))
        db.execute(
            """INSERT INTO paper_cross_opening(day,account,frozen,codes,phase)
                      VALUES (?,?,?,?,?) ON CONFLICT(day,account) DO UPDATE SET
                      frozen=excluded.frozen,codes=excluded.codes WHERE first_poll IS NULL""",
            (*keys, plan["frozen"], encoded, Phase.PLANNED),
        )
        if polling:
            at = stamp.isoformat()
            db.execute(
                """UPDATE paper_cross_opening SET first_poll=coalesce(first_poll,?),last_poll=?,
                          rounds=rounds+1,phase=?,finished=NULL WHERE day=? AND account=? AND phase<>?""",
                (at, at, Phase.FETCHING, *keys, Phase.MATCHED),
            )


def mark(db, day, account, phase, stamp, *, pending=False, missing=None):
    db.execute(
        """UPDATE paper_cross_opening SET phase=?,finished=?,rights_pending=?,missing=?
                  WHERE day=? AND account=? AND phase<>?""",
        (
            phase,
            None if phase == Phase.VERIFYING else stamp.isoformat(),
            int(pending),
            json.dumps(missing, ensure_ascii=False) if missing is not None else None,
            day,
            account,
            Phase.MATCHED,
        ),
    )


def eligible(bar, code, end):
    return (
        isinstance(bar, MinutePriceBar)
        and bar.symbol.code == code
        and valid_bar(bar)
        and bar.symbol.market == ("SH" if code.startswith("6") else "SZ")
        and bar.observed_at == end
        and bar.volume > 0
        and not getattr(bar, "estimated_volume", False)
    )


def record(db, code, end, at, bar, trace):
    """A failed or late refresh must never replace an accepted quote."""
    day = end.date().isoformat()
    saved = db.execute(
        "SELECT attempts FROM paper_cross_open_quote WHERE day=? AND code=?", (day, code)
    ).fetchone()
    merged = {"openingQuoteAttempts": {code: json.loads(saved[0]) if saved else []}}
    record_attempts(merged, {code: trace})
    attempts = merged["openingQuoteAttempts"][code]
    db.execute(
        """INSERT INTO paper_cross_open_quote VALUES (?,?,?,?,?)
                  ON CONFLICT(day,code) DO UPDATE SET recorded=excluded.recorded,attempts=excluded.attempts,
                  bar=excluded.bar WHERE paper_cross_open_quote.bar IS NULL""",
        (
            day,
            code,
            at.isoformat(),
            json.dumps(attempts, ensure_ascii=False),
            bar.model_dump_json() if bar else None,
        ),
    )
    return attempts


def restore(db, codes, end, stamp):
    """Only the same opening may reuse an already observed, validated first bar."""
    found = {}
    if not end <= stamp < end + timedelta(minutes=5):
        return found
    for code, recorded, raw, attempts in db.execute(
        "SELECT code,recorded,bar,attempts FROM paper_cross_open_quote WHERE day=? AND bar IS NOT NULL",
        (str(end.date()),),
    ):
        if code not in codes:
            continue
        try:
            if not end + timedelta(seconds=3) <= datetime.fromisoformat(recorded) <= stamp:
                continue
            bar = MinutePriceBar.model_validate_json(raw)
            trace = json.loads(attempts)
        except (ValueError, TypeError):
            continue
        if eligible(bar, code, end):
            found[code] = (bar, trace)
    return found


def gaps(codes, attempts):
    return [
        {"code": code, "reason": attempts[code][-1]["result"] if attempts.get(code) else "没有取价回执"}
        for code in sorted(codes)
    ]


def has_journal(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='paper_cross_opening'").fetchone() is not None


def last_missed(db, versions, now):
    """Read the last missed session for this pair even when NAV cannot be verified."""
    main, peer = (v["id"] for v in versions)
    rows = db.execute(
        """SELECT substr(coalesce(json_extract(e.value,'$.available'),p.at),1,10) AS session,
                  p.id,json_extract(e.value,'$.code')
           FROM paper_point p, json_each(p.point,'$.events') e
           WHERE p.id IN (?,?) AND p.at<=?
             AND json_extract(e.value,'$.reason')='开盘撮合窗口已过'
             AND json_type(e.value,'$.code')='text'
           ORDER BY session DESC,p.id,3""",
        (main, peer, now.isoformat()),
    )
    day, grouped = None, {}
    for session, account, code in rows:
        if day and day != session:
            break
        day = session
        grouped.setdefault(account, []).append(code)
    if not day:
        return None
    tracked = has_journal(db)
    legs = []
    for account, codes in grouped.items():
        row = None
        if tracked:
            row = db.execute(
                "SELECT phase,rounds FROM paper_cross_opening WHERE day=? AND account=?", (day, account)
            ).fetchone()
        legs.append(
            {
                "account": account,
                "codes": codes,
                "phase": row[0] if row else None,
                "rounds": row[1] if row else None,
            }
        )
    return {"day": day, "accounts": legs}


def latest(db, account, now):
    if not has_journal(db):
        return None
    row = db.execute(
        """SELECT day,frozen,codes,first_poll,last_poll,rounds,phase,finished,rights_pending,missing
                        FROM paper_cross_opening WHERE account=? AND day<=? ORDER BY day DESC LIMIT 1""",
        (account, str(now.date())),
    ).fetchone()
    if not row:
        return None
    day, frozen, raw, first, last, rounds, phase, finished, pending, saved = row
    codes = json.loads(raw)
    if saved is not None:
        missing = json.loads(saved)
    elif not rounds:
        missing = gaps(codes, {})
    else:
        ready, attempts = set(), {}
        for code, valid, trace in db.execute(
            "SELECT code,bar IS NOT NULL,attempts FROM paper_cross_open_quote WHERE day=?", (day,)
        ):
            if valid:
                ready.add(code)
            elif code in codes:
                attempts[code] = json.loads(trace)
        missing = gaps(set(codes) - ready, attempts)
    deadline = datetime.combine(datetime.fromisoformat(day).date(), time(9, 40), SHANGHAI)
    return {
        "day": day,
        "account": account,
        "frozen": frozen,
        "rounds": rounds,
        "first": first,
        "last": last,
        "phase": phase,
        "finished": finished,
        "rightsPending": bool(pending),
        "expired": phase != Phase.MATCHED and now >= deadline,
        "required": len(codes),
        "ready": len(codes) - len(missing),
        "missing": missing,
    }
