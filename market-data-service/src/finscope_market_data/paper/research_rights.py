"""Research books retain entitlement quantities even if the underlying was subsequently sold."""

import asyncio
from collections import defaultdict
from copy import deepcopy
from datetime import date, timedelta


def apply(book, day):
    claims = book.get("entitlements", {})
    for claim in claims.values():
        if not claim.get("verified"):
            continue
        code = claim["code"]
        for a in claim["events"]:
            if a.get("termsKnown") is False:
                continue
            base = claim["shares"]
            cash = round(base * a["dividend_per_share"], 2)
            n = int(base * a["per_share_bonus"])
            if not a.get("recognized"):
                book["dividendReceivable"] = round(
                    book.get("dividendReceivable", 0) + cash, 2
                )
                book["realized"] = round(book.get("realized", 0) + cash, 2)
                if n:
                    p = book["positions"].setdefault(
                        code, dict(cost=0, lots=[], **claim["profile"])
                    )
                    p["lots"].append(["9999-12-31", n])
                a["recognized"] = True
            if (
                cash
                and a.get("pay_date")
                and a["pay_date"] <= day
                and not a.get("paid")
            ):
                book["cash"] = round(book["cash"] + cash, 2)
                book["dividendReceivable"] = round(book["dividendReceivable"] - cash, 2)
                a["paid"] = True
            if (
                n
                and a.get("listing_date")
                and a["listing_date"] <= day
                and not a.get("released")
            ):
                p = book["positions"][code]
                p["lots"].remove(["9999-12-31", n])
                p["lots"].append(
                    [
                        (
                            date.fromisoformat(a["listing_date"]) - timedelta(days=1)
                        ).isoformat(),
                        n,
                    ]
                )
                a["released"] = True


def capture(book, day):
    claims = book.setdefault("entitlements", {})
    for c, p in book["positions"].items():
        n = sum(q for d, q in p["lots"] if d < day)
        if n:
            claims.setdefault(
                day + "/" + c,
                dict(
                    code=c,
                    day=day,
                    shares=n,
                    verified=False,
                    profile={
                        key: p[key]
                        for key in ("mark", "price", "entry", "sector", "start", "name")
                        if key in p
                    },
                ),
            )


async def refresh(paper, book, day, *, only_current=False, recent_days=None):
    capture(book, day)
    lower = day if only_current else (str(date.fromisoformat(day) - timedelta(days=recent_days)) if recent_days else None)
    for claim in book.get("entitlements", {}).values():
        if claim["day"] > day or lower and claim["day"] < lower:
            continue
        if needs_check(claim) and hasattr(paper, "action_events"):
            events = await paper.action_events(claim["code"], claim["day"], claim["day"])
            merge(claim, events)
    apply(book, day)


def needs_check(claim):
    return not claim.get("verified") or any(
        (a["dividend_per_share"] and not a.get("paid"))
        or (a["per_share_bonus"] and not a.get("released"))
        for a in claim.get("events", [])
    )


def merge(claim, events):
    if events is None:
        return
    due = [a for a in events if a["ex_date"] == claim["day"]]
    if any(a.get("termsKnown") is False for a in due):
        return
    existing = {e["ex_date"]: e for e in claim.get("events", [])}
    for a in due:
        old = existing.get(a["ex_date"], {})
        if old.get("recognized") and any(
            old[k] != a[k] for k in ("dividend_per_share", "per_share_bonus")
        ):
            claim["conflict"] = True
            continue
        existing[a["ex_date"]] = {**old, **{k: v for k, v in a.items() if v is not None}}
    claim.update(verified=True, events=list(existing.values()))


def has_pending(book):
    return any(needs_check(claim) for claim in book.get("entitlements", {}).values())


async def refresh_closing(paper, book, day):
    capture(book, day)
    if not hasattr(paper, "action_events"):
        apply(book, day)
        return
    groups = defaultdict(list)
    for claim in book["entitlements"].values():
        if claim["day"] <= day and needs_check(claim):
            groups[claim["code"]].append(claim)
    current = {code for code, claims in groups.items() if any(c["day"] == day for c in claims)}
    # Visit codes no longer held in round-robin order, even if a provider is down.
    cursor = book.get("crossRightsCursor", "")
    older = sorted(groups.keys() - current, key=lambda code: (code <= cursor, code))[:8]
    if older:
        book["crossRightsCursor"] = older[-1]
    limit = asyncio.Semaphore(4)

    async def check(code):
        claims = groups[code]
        start = min(c["day"] for c in claims)
        last = max(c["day"] for c in claims)
        # Known but unpaid rights can receive updated payment or listing terms.
        async with limit:
            try:
                async with asyncio.timeout(5):
                    events = await paper.action_events(code, start, last)
            except TimeoutError:
                return
        for claim in claims:
            merge(claim, events)

    try:
        async with asyncio.timeout(12):
            await asyncio.gather(*(check(code) for code in [*older, *sorted(current)]))
    except TimeoutError:
        pass
    apply(book, day)


def unresolved(book):
    return [
        k
        for k, v in book.get("entitlements", {}).items()
        if not v["verified"]
        or v.get("conflict")
        or any(a.get("allotment_ratio", 0) > 0 for a in v.get("events", []))
    ]


async def adjusted(paper, block, day):
    out = dict(block, book=deepcopy(block["book"]))
    await refresh(paper, out["book"], day)
    return out
