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


def pure_cash(event):
    return (event.get("currency") == "CNY" and event.get("per_share_bonus") == 0
            and not event.get("allotment_ratio") and not event.get("listing_date")
            and ("event_types" not in event or event["event_types"] == ["CASH_DIVIDEND"])
            and research_rights.valid_terms(event) and event["dividend_per_share"] > 0)


def eligible(key, claim, through):
    if (claim.get("conflict") or claim.get("confirmedEmptyAt") or claim["day"] > through
            or key != f"{claim['day']}/{claim['code']}"):
        return False
    events = claim.get("events")
    if not events:
        return True
    # The primary source may have posted the gross receivable but omitted the pay date.
    event = events[0]
    return (len(events) == 1 and claim.get("verified") and claim.get("shares", 0) > 0
            and event.get("recognized") and not event.get("paid") and not event.get("pay_date")
            and event.get("ex_date") == claim["day"] and pure_cash(event))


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
                if key in pending or claim.get("events") or not claim.get("verified"):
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
    rows = data.get("dividends")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        return None
    events = [e for e in rows if e.get("ex_date") == day]
    if len(events) != 1 or day not in data["exDates"]:
        return None
    event = events[0]
    if event.get("source") != "BAOSTOCK_DIVIDEND_BEFORE_TAX" or not event.get("pay_date") or not pure_cash(event):
        return None
    return {k: event[k] for k in ("ex_date", "pay_date", "source", "dividend_per_share", "per_share_bonus", "currency")}


def receivables_match(book):
    outstanding = sum(research_rights.cash_amount(claim, event)
                      for claim in book["entitlements"].values() for event in claim.get("events", [])
                      if event.get("recognized") and not event.get("paid") and event.get("dividend_per_share"))
    return round(outstanding, 2) == book.get("dividendReceivable")


def confirm_claim(book, claim, evidence):
    """Supplement terms only. The next regular mark handles cash without changing past trades."""
    if claim["day"] not in evidence["exDates"]:
        if claim.get("events"):
            return False
        claim.update(verified=True, events=[], confirmedEmptyAt=evidence["at"], emptyCheck=evidence)
        return True

    event = cash_terms(evidence, claim["day"])
    if not event or claim.get("shares", 0) <= 0:
        return False
    if claim.get("events"):
        old = claim["events"][0]
        if old["dividend_per_share"] != event["dividend_per_share"] or not receivables_match(book):
            return False
        old["pay_date"] = event["pay_date"]
    elif claim.get("verified"):
        return False
    else:
        research_rights.merge(claim, [event])
    claim["cashCheck"] = evidence
    return True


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
                if claim and eligible(key, claim, evidence["throughDate"]) and confirm_claim(book, claim, evidence):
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
        async with limit:
            history = await paper.full_action_history(code) if use_history else None
            evidence = history.evidence(min(days), max(days)) if history else None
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
                primary = history.events.get(day) if history else None
                if primary and (not pure_cash(primary) or primary["dividend_per_share"] != event["dividend_per_share"]
                                or primary.get("pay_date") not in (None, event["pay_date"])):
                    continue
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
