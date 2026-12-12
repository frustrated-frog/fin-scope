"""Compact latest-session read model shared by the overview and paper terminal."""
import json
import logging

from .cross_targets import event_reason

log = logging.getLogger(__name__)


def _session(lab, db, account, now):
    version = account["id"]
    day = (account["last_at"] or "")[:10]
    daily_rule = bool(account["cadence"])
    health = None if daily_rule else lab.execution_health(db, version, account, now)
    points = [json.loads(r[0]) for r in db.execute(
        "SELECT point FROM paper_point WHERE id=? AND at>=? AND at<? ORDER BY at LIMIT 256",
        (version, day, day + "Z"))]
    prior = db.execute("SELECT point FROM paper_point WHERE id=? AND at<? ORDER BY at DESC LIMIT 1",
                       (version, day)).fetchone()
    summary = lab.day_summary(points, json.loads(prior[0]) if prior else None, account["capital"])
    if summary:
        blocked = sum(g["count"] for g in summary["decisions"] if g["action"] == "未成交")
        summary = {k: summary[k] for k in ("at", "pnl", "fees", "fills", "equity")}
        summary["blocked"] = blocked
    daily = [dict(at=at, equity=equity) for at, equity in db.execute("""
        SELECT p.at, json_extract(p.point,'$.equity') FROM paper_point p
        WHERE p.id=? AND p.at IN (
          SELECT max(at) FROM paper_point WHERE id=? GROUP BY substr(at,1,10)
          HAVING ?=0 OR substr(max(at),12,5)='15:00' ORDER BY max(at) DESC LIMIT 20
        ) ORDER BY p.at""", (version, version, int(daily_rule)))]
    tape = []
    for p in points:
        if not (p["events"] or p.get("entryCashBlocks") or p.get("orderWindowBlocks")):
            continue
        item = {k: p[k] for k in ("at", "entryCashBlocks", "orderWindowBlocks") if k in p}
        item["events"] = [dict(code=e["code"], side=e["side"], action=e["action"],
                               reason=event_reason(e), quantity=e.get("quantity")) for e in p["events"]]
        tape.append(item)
    return dict(day=day, daySummary=summary, points=tape, daily=daily, executionHealth=health)


def snapshot(lab, ids, now):
    accounts = {}
    codes = set()
    with lab.db() as db:
        db.execute("BEGIN")
        for row in db.execute("""
            SELECT a.id,a.started,a.lifecycle,a.book,json_extract(v.spec,'$.capital') AS capital,
                   json_extract(v.spec,'$.rule.crossCadence') AS cadence,
                   (SELECT max(at) FROM paper_point WHERE id=a.id) AS last_at
            FROM paper_account a JOIN paper_version v USING(id)
            WHERE a.id IN (SELECT value FROM json_each(?))""", (json.dumps(ids),)):
            try:
                account = _session(lab, db, row, now)
            except (KeyError, TypeError, ValueError):
                log.warning("Invalid session for paper account %s", row["id"], exc_info=True)
                continue
            accounts[str(row["id"])] = account
            for p in account["points"]:
                codes.update(e["code"] for e in p["events"])
                codes.update(p.get("entryCashBlocks", {}))
                codes.update(p.get("orderWindowBlocks", []))
    return dict(accounts=accounts, codes=sorted(codes), stockNames=lab.name_lookup(codes) if lab.name_lookup and codes else {})
