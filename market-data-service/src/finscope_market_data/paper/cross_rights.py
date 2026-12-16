"""Post-close ex-date checks for frozen market-wide books. No historical point is edited."""
import asyncio
import json
import logging
from collections import defaultdict
from datetime import date, datetime, timedelta

from ..providers.baostock_actions import BaostockActionProvider
from ..providers.base import ProviderError
from .engine import SHANGHAI

log = logging.getLogger(__name__)
BATCH = 12


def eligible(key, claim, through):
    return (not claim.get("events") and not claim.get("conflict") and not claim.get("confirmedEmptyAt")
            and claim["day"] <= through and key == f"{claim['day']}/{claim['code']}")


def requests(paper, through):
    """Verified empty claims can still have earlier marks waiting for dated confirmation."""
    by_code = defaultdict(list)
    since = str(date.fromisoformat(through) - timedelta(days=90))
    with paper.db() as db:
        rows = db.execute("""SELECT a.id,a.revision,json_extract(a.book,'$.entitlements')
            FROM paper_account a JOIN paper_version v USING(id)
            WHERE a.lifecycle='RUNNING' AND json_type(v.spec,'$.rule.crossCadence')='text'
            AND json_type(a.book,'$.personalProfile') IS NULL
            AND json_type(a.book,'$.entitlements')='object'""").fetchall()
        for account, revision, raw in rows:
            candidates = {k: c for k, c in json.loads(raw).items() if eligible(k, c, through)}
            if not candidates:
                continue
            pending = {key for key, in db.execute("""SELECT DISTINCT k.value FROM paper_point p,
                json_each(p.point,'$.unresolvedActions') k WHERE p.id=? AND p.at>=?
                AND substr(p.at,12,5)='15:00'""", (account, since))}
            for key, claim in candidates.items():
                if key in pending or not claim.get("verified"):
                    by_code[claim["code"]].append((account, revision, key, claim["day"]))
    return by_code


def verify(provider, code, days):
    symbol = code + (".SH" if code.startswith("6") else ".SZ")
    start, end = min(days), max(days)
    try:
        data = provider.fetch(symbol, date.fromisoformat(start), date.fromisoformat(end))
        if (data["status"] != "COVERED" or data["instrumentCode"] != symbol
                or data["source"] != BaostockActionProvider.source or data["fromDate"] != start
                or data["throughDate"] != end or not isinstance(data["exDates"], list)
                or any(not start <= date.fromisoformat(d).isoformat() <= end for d in data["exDates"])):
            return None
        return data
    except (ProviderError, OSError, KeyError, TypeError, ValueError):
        log.warning("权益复核未取得完整区间 code=%s start=%s end=%s", code, start, end)
        return None


def confirm(paper, updates):
    confirmed = 0
    with paper.db() as db:
        db.execute("BEGIN IMMEDIATE")
        for (account, revision), checks in updates.items():
            row = db.execute("""SELECT book FROM paper_account WHERE id=? AND revision=?
                AND lifecycle='RUNNING'""", (account, revision)).fetchone()
            if not row:
                continue
            book = json.loads(row[0])
            changed = 0
            for key, evidence in checks.items():
                claim = book["entitlements"].get(key)
                if claim and eligible(key, claim, evidence["throughDate"]):
                    claim.update(verified=True, events=[], confirmedEmptyAt=evidence["at"], emptyCheck=evidence)
                    changed += 1
            if changed:
                updated = db.execute("""UPDATE paper_account SET book=?,revision=revision+1
                    WHERE id=? AND revision=? AND lifecycle='RUNNING'""",
                                     (json.dumps(book, ensure_ascii=False, allow_nan=False), account, revision))
                confirmed += changed * updated.rowcount
    return confirmed


async def recover(paper, through, cursor="", *, provider=None):
    pending = await asyncio.to_thread(requests, paper, through)
    codes = sorted(pending, key=lambda c: (c <= cursor, c))[:BATCH]
    if not codes:
        return ""
    provider = provider or BaostockActionProvider()
    limit = asyncio.Semaphore(3)
    updates = defaultdict(dict)

    async def query(code):
        items = pending[code]
        async with limit:
            data = await asyncio.to_thread(verify, provider, code, {i[3] for i in items})
        if data is None:
            return
        data = {k: data[k] for k in ("instrumentCode", "fromDate", "throughDate", "source", "exDates")}
        data["at"] = datetime.now(SHANGHAI).isoformat()
        for account, revision, key, day in items:
            if day not in data["exDates"]:
                updates[account, revision][key] = data

    await asyncio.gather(*(query(code) for code in codes))
    count = await asyncio.to_thread(confirm, paper, updates) if updates else 0
    log.info("市场模拟权益复核 through=%s symbols=%d checked=%d confirmed=%d cursor=%s",
             through, len(pending), len(codes), count, codes[-1])
    return codes[-1]


def reconcile(db, account, points, *, cutoff=None):
    """Use later negative evidence for retrospective reporting, respecting research cutoffs."""
    pending = [p for p in points if p.get("unresolvedActions")]
    if not any(isinstance(k, str) and "/" in k for p in pending for k in p["unresolvedActions"]):
        return
    row = db.execute("SELECT json_extract(book,'$.entitlements') FROM paper_account WHERE id=?", (account,)).fetchone()
    claims = json.loads(row[0]) if row and row[0] else {}
    for point in pending:
        unresolved = []
        for key in point["unresolvedActions"]:
            claim = claims.get(key, {})
            check = claim.get("emptyCheck", {})
            code, day = claim.get("code", ""), claim.get("day", "")
            if (check.get("source") == BaostockActionProvider.source and claim.get("verified")
                    and not claim.get("conflict") and claim.get("events") == [] and key == day + "/" + code
                    and check.get("instrumentCode") == code + (".SH" if code.startswith("6") else ".SZ")
                    and check["fromDate"] <= day <= check["throughDate"] and day not in check["exDates"]
                    and check["at"] == claim.get("confirmedEmptyAt") and (not cutoff or check["at"] <= cutoff.isoformat())):
                point.setdefault("confirmedEmpty", {})[key] = check["at"]
            else:
                unresolved.append(key)
        point["unresolvedActions"] = unresolved
