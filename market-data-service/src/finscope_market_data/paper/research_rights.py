"""Research books retain entitlement quantities even if the underlying was subsequently sold."""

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
        if lower and claim["day"] < lower:
            continue
        if claim.get("verified") and not any(
            (a["dividend_per_share"] and not a.get("paid"))
            or (a["per_share_bonus"] and not a.get("released"))
            for a in claim["events"]
        ):
            continue
        if not hasattr(paper, "action_events"):
            continue
        events = await paper.action_events(claim["code"], claim["day"], claim["day"])
        if events is None or any(e.get("termsKnown") is False for e in events):
            continue
        existing = {e["ex_date"]: e for e in claim.get("events", [])}
        for a in events:
            if a["ex_date"] != claim["day"]:
                continue
            old = existing.get(a["ex_date"], {})
            if old.get("recognized") and any(
                old[k] != a[k] for k in ("dividend_per_share", "per_share_bonus")
            ):
                claim["conflict"] = True
                continue
            existing[a["ex_date"]] = {
                **old,
                **{k: v for k, v in a.items() if v is not None},
            }
        claim.update(verified=True, events=list(existing.values()))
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
