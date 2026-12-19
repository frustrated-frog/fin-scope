"""Predeclare a cohort of independently funded pairs. Evaluation only reads existing close ledgers."""

import json
from datetime import date, datetime, time
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from types import SimpleNamespace

from ..forecast.trading_calendar import next_session
from . import cross_mix as mix
from . import cross_mix_report as desk
from .alpha_daily import get
from .cross_execution import ArchivedTape
from .engine import SHANGHAI

PROTOCOL = "funded-pairs-v1"
HORIZON = 20


def path(root):
    return root / f"{PROTOCOL}.json"


def member(series, base):
    point = series.closes.get(base)
    if not point:
        raise ValueError("缺少冻结起点的收盘记录")
    identity = {k: series.info[k] for k in ("job", "family", "version", "capital")}
    evidence = {k: point[k] for k in ("equity", "holdings", "positionValues", "cash", "receivable")}
    raw = json.dumps([identity, base, evidence], allow_nan=False, sort_keys=True)
    return {**identity, "equity": point["equity"], "digest": sha256(raw.encode()).hexdigest()}


def schedule(base):
    current = date.fromisoformat(base)
    days = []
    for _ in range(HORIZON):
        current = next_session(current)
        if not current:
            break
        days.append(str(current))
    return days


def validate(archive, now):
    base = archive["base"]
    days = schedule(base)
    stamp = datetime.fromisoformat(archive["createdAt"])
    members = archive["members"]
    if (
        not days
        or archive["protocol"] != PROTOCOL
        or archive["target"] != HORIZON
        or archive["first"] != days[0]
        or stamp.tzinfo is None
        or stamp > now
        or stamp < datetime.combine(date.fromisoformat(base), time(15), SHANGHAI)
        or stamp >= datetime.combine(date.fromisoformat(days[0]), time(9, 30), SHANGHAI)
        or not 2 <= len(members) <= desk.MAX_PARTNERS + 1
        or len({m["job"] for m in members}) != len(members)
        or len({m["version"] for m in members}) != len(members)
    ):
        raise ValueError("组合观察登记时间、日历或成员无效")
    return days


def register(lab):
    """One local research snapshot before the first open. Never create trading accounts or write the database."""
    destination = path(lab.path.parent)
    if destination.exists():
        existing = get(destination)
        validate(existing, datetime.now(SHANGHAI))
        return existing
    now = datetime.now(SHANGHAI)
    members = []
    with ArchivedTape.read(lab.path) as db:
        db.execute("BEGIN")
        for info, study in desk.catalog(db, 0, None, "forward"):
            main = next(v for v in study["versions"] if not v["control"])
            if not db.execute(
                "SELECT 1 FROM paper_account WHERE id=? AND lifecycle='RUNNING'", (main["id"],)
            ).fetchone():
                continue
            members.append(desk.read_series(db, lab, info, study, "forward", now))
    last = {s.info["end"] for s in members}
    if len(last) != 1:
        raise ValueError("仅在全部在用主策略完成同日结算后登记")
    base = last.pop()
    first = next_session(date.fromisoformat(base))
    archive = {
        "protocol": PROTOCOL,
        "target": HORIZON,
        "base": base,
        "first": str(first),
        "createdAt": datetime.now(SHANGHAI).isoformat(),
        "members": [member(s, base) for s in members],
    }
    validate(archive, datetime.now(SHANGHAI))
    with NamedTemporaryFile("w", dir=destination.parent, encoding="utf-8", delete=False) as tmp:
        try:
            json.dump(archive, tmp, ensure_ascii=False, allow_nan=False)
            tmp.flush()
            destination.hardlink_to(tmp.name)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    return archive


def summary(left, right, *, since=None):
    report = mix.compare(left, right, since=since)
    return {k: v for k, v in report.items() if k != "rows"}


def registration(archive, days):
    n = len(archive["members"])
    return {
        "base": archive["base"],
        "first": days[0],
        "createdAt": archive["createdAt"],
        "target": HORIZON,
        "pairs": n * (n - 1) // 2,
        "deadline": days[-1] if len(days) == HORIZON else None,
    }


def observe(archive, books, now):
    """Keep the initial lots and budgets. Cut off at the twentieth verified session, even on later reads."""
    days = validate(archive, now)
    enrolled = archive["members"]
    base = archive["base"]
    result = registration(archive, days)
    for series in books:
        if member(series, base) not in enrolled:
            raise ValueError("当前策略或起始持仓与预登记成员不符")
    if min(s.info["end"] for s in books) == base:
        return {**result, "days": 0, "reason": "等待冻结后的首次共同结算"}
    report = summary(*books, since=base)
    count = report["days"]
    if count > len(days) or report["end"] != days[count - 1]:
        raise ValueError("实际结算与预登记观察日程不符")
    return {**result, **report}


def forward_pair(db, lab, pair, cutoff):
    if any(not study.get("versions") for _, study in pair):
        raise ValueError("至少一项研究尚未建立配对模拟")
    return [
        desk.read_series(db, lab, info | {"source": "forward"}, study, "forward", cutoff) for info, study in pair
    ]


def observation_cutoff(days, now):
    end = datetime.combine(date.fromisoformat(days[-1]), time.max, SHANGHAI)
    return min(now, end)


def observation(db, lab, pair, now):
    try:
        archive = get(path(lab.path.parent))
        if not archive:
            return {"reason": "尚未登记独立组合观察"}
        keys = {(m["job"], m["family"]) for m in archive["members"]}
        if any((i["job"], i["family"]) not in keys for i, _ in pair):
            return {"reason": "该组合未纳入本期预登记"}
        days = validate(archive, now)
        books = forward_pair(db, lab, pair, observation_cutoff(days, now))
        return observe(archive, books, now)
    except (OSError, KeyError, TypeError, IndexError, json.JSONDecodeError):
        return {"reason": "预登记观察档案不完整"}
    except ValueError as error:
        return {"reason": str(error)}


def check(lab, query):
    """Explicitly requested cross-phase review, separate from single-phase and authoring inputs."""
    job, second = query.researchJob, query.second
    if not job or not second or not query.researchFamily or not query.partnerFamily or job == second:
        raise ValueError("请选择两项不同的日频研究")
    result = {"job": job, "family": query.researchFamily, "second": second, "partnerFamily": query.partnerFamily}
    now = datetime.now(SHANGHAI)
    with ArchivedTape.read(lab.path) as db:
        db.execute("BEGIN")
        records = {(i["job"], i["family"]): (i, s) for i, s in desk.catalog(db, job, second, None, pair_only=True)}
        try:
            pair = [records[job, query.researchFamily], records[second, query.partnerFamily]]
        except KeyError as error:
            raise ValueError("只支持已完成的全市场日频持仓研究") from error
        methods = {i["source"] for i, _ in pair}
        result["historySource"] = next(iter(methods)) if len(methods) == 1 else None
        for phase in ("development", "holdout"):
            if len(methods) != 1:
                result[phase] = {"reason": "两份历史档案撮合口径不同"}
                continue
            try:
                result[phase] = summary(*(desk.read_series(db, lab, i, s, phase, now) for i, s in pair))
            except ValueError as error:
                result[phase] = {"reason": str(error)}
        try:
            result["forward"] = summary(*forward_pair(db, lab, pair, now))
        except ValueError as error:
            result["forward"] = {"reason": str(error)}
        result["observation"] = observation(db, lab, pair, now)
    return result


if __name__ == "__main__":
    from argparse import ArgumentParser

    from ..snapshot_store import SnapshotStore

    parser = ArgumentParser(description="登记全市场主策略全部两两组合，不创建账户或委托")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    root = parser.parse_args().data_dir
    data = register(
        SimpleNamespace(
            path=root / "paper-trading.db",
            index_store=SnapshotStore(root / "market-data-snapshots.db", read_only=True),
        )
    )
    print(data["base"], data["first"], data["target"], len(data["members"]))
