"""Post-close ex-date checks for frozen market-wide books. No historical point is edited."""
import asyncio
import json
import logging
from collections import defaultdict
from datetime import date, datetime, timedelta

from ..providers.baostock_actions import BaostockActionProvider
from ..providers.base import ProviderError
from . import action_history, research_rights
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


def cash_terms(data, day):
    """Only explicit, unambiguous gross cash distributions validated by the existing adapter."""
    events = [e for e in data.get("dividends") or [] if e.get("ex_date") == day]
    if len(events) != 1 or day not in data["exDates"]:
        return None
    event = events[0]
    if (event.get("source") != "BAOSTOCK_DIVIDEND_BEFORE_TAX" or event.get("currency") != "CNY"
            or not event.get("pay_date") or event.get("per_share_bonus") != 0 or event.get("allotment_ratio", 0)
            or not research_rights.valid_terms(event) or event["dividend_per_share"] <= 0):
        return None
    return {k: event[k] for k in ("ex_date", "pay_date", "source", "dividend_per_share", "per_share_bonus", "currency")}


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
                if not claim or not eligible(key, claim, evidence["throughDate"]):
                    continue
                if claim["day"] in evidence["exDates"]:
                    event = cash_terms(evidence, claim["day"])
                    if not event or claim.get("verified") or claim.get("shares", 0) <= 0:
                        continue
                    # Post only on the next normal mark through research_rights.apply, never retro-trade.
                    research_rights.merge(claim, [event])
                    claim["cashCheck"] = evidence
                else:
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
    use_history = provider is None and hasattr(paper, "full_action_history")
    provider = provider or BaostockActionProvider()
    limit = asyncio.Semaphore(3)
    updates = defaultdict(dict)

    async def query(code):
        items = pending[code]
        days = {i[3] for i in items}
        evidence = None
        async with limit:
            if use_history:
                history = await paper.full_action_history(code)
                if history:
                    evidence = history.evidence(min(days), max(days))
            if not evidence or days.intersection(evidence["exDates"]):
                data = await asyncio.to_thread(verify, provider, code, days)
                if not evidence:
                    if data is None:
                        return
                    evidence = {k: data[k] for k in ("instrumentCode", "fromDate", "throughDate", "source", "exDates")}
                elif data and set(data["exDates"]) != set(evidence["exDates"]):
                    log.warning("权益复核来源冲突 code=%s", code)
                    return
            else:
                data = None
        evidence["at"] = datetime.now(SHANGHAI).isoformat()
        for account, revision, key, day in items:
            if day not in evidence["exDates"]:
                updates[account, revision][key] = evidence
            elif data and (event := cash_terms(data, day)):
                updates[account, revision][key] = {**data, "at": evidence["at"], "dividends": [event]}

    await asyncio.gather(*(query(code) for code in codes))
    count = await asyncio.to_thread(confirm, paper, updates) if updates else 0
    log.info("市场模拟权益复核 through=%s symbols=%d checked=%d confirmed=%d cursor=%s",
             through, len(pending), len(codes), count, codes[-1])
    return codes[-1]


def covered_day(check, day):
    if check.get("source") == BaostockActionProvider.source:
        return True
    if check.get("source") != action_history.SOURCE or type(check.get("historyCount")) is not int:
        return False
    try:
        observed = datetime.fromisoformat(check["retrievedAt"])
        confirmed = datetime.fromisoformat(check["at"])
        close = datetime.fromisoformat(day + "T15:00:00+08:00")
        return check["historyCount"] > 0 and close <= observed <= confirmed
    except (KeyError, TypeError, ValueError):
        return False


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
            if (covered_day(check, day) and claim.get("verified")
                    and not claim.get("conflict") and claim.get("events") == [] and key == day + "/" + code
                    and check.get("instrumentCode") == code + (".SH" if code.startswith("6") else ".SZ")
                    and check.get("fromDate", "9999") <= day <= check.get("throughDate", "")
                    and isinstance(check.get("exDates"), list) and day not in check["exDates"]
                    and check.get("at") and check["at"] == claim.get("confirmedEmptyAt")
                    and (not cutoff or check["at"] <= cutoff.isoformat())):
                point.setdefault("confirmedEmpty", {})[key] = check["at"]
            else:
                unresolved.append(key)
        point["unresolvedActions"] = unresolved
