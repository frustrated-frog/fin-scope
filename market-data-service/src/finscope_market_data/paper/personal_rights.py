"""Resolve a private close's missed rights checks without changing the original valuation."""
import asyncio
import json

from .engine import SHANGHAI


async def confirm_empty(lab, book, day, stamp):
    # Only a confirmed absence of events leaves every historical amount and lot unchanged.
    pending = [c for c in book.get("entitlements", {}).values() if c["day"] == day
               and not c.get("verified") and not c.get("conflict") and not c.get("events")]
    if not pending or not hasattr(lab, "action_events"):
        return False
    limit = asyncio.Semaphore(4)

    async def confirm(claim):
        async with limit:
            try:
                async with asyncio.timeout(12):
                    events = await lab.action_events(claim["code"], day, day)
            except TimeoutError:
                return False
        if events != []:
            return False
        claim.update(verified=True, events=[], confirmedEmptyAt=stamp.astimezone(SHANGHAI).isoformat())
        return True

    return any(await asyncio.gather(*(confirm(c) for c in pending[:8])))


def reconcile(db, account, points):
    """Apply dated confirmations to the read projection only, never UPDATE paper_point."""
    pending = [p for p in points if p.get("unresolvedActions")]
    if not pending:
        return
    record = db.execute("SELECT json_extract(book,'$.entitlements') FROM paper_account WHERE id=?",
                        (account,)).fetchone()
    claims = json.loads(record[0]) if record and record[0] else {}
    for point in pending:
        unresolved = []
        for key in point["unresolvedActions"]:
            claim = claims.get(key, {})
            if (claim.get("verified") and claim.get("events") == [] and not claim.get("conflict")
                    and key == f"{claim.get('day')}/{claim.get('code')}" and claim.get("confirmedEmptyAt")):
                point.setdefault("confirmedEmpty", {})[key] = claim["confirmedEmptyAt"]
            else:
                unresolved.append(key)
        point["unresolvedActions"] = unresolved
