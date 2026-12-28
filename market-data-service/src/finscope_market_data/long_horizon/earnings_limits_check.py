"""Confirm which books could legitimately change when the execution tape is corrected."""
from collections import Counter

from . import earnings_issues as issues, earnings_limits_notices as notices, verify


def exposure(book):
    cash, swap = notices.CASH, notices.SWAP
    events = book["orders"]
    cutoff = book["curve"][-1]["day"]
    conflict = [e for e in events if e["code"] == cash.code and e["day"] == cash.ex and e["kind"] == "CONFLICT"]
    lost = [e for e in events if e["kind"] == "WRITE_DOWN"]
    shares = 0
    if cutoff >= swap.listing:
        shares = issues.holdings(events, swap.record)[swap.source]
    if (len(conflict) > 1 or any(e["credited"] or e["bonus"] for e in conflict)
            or len(lost) > 1 or any(e["code"] != swap.source or e["day"] != "2026-11-13"
                                   or verify.cents(e["loss"]) != 1306*shares for e in lost)):
        raise ValueError("初版除息冲突或减记不符")
    return bool(conflict), shares, bool(lost)


def prefix(book, day):
    n = sum(row["day"] < day for row in book["curve"])
    return (book["capital"], book["curve"][:n], book["contributions"][:n],
            [e for e in book["orders"] if e["day"] < day],
            [s for s in book["selections"] if s["day"] < day])


def compare(old, revised, mode):
    cash, swap = notices.CASH, notices.SWAP
    conflict, shares, lost = exposure(old)
    if not conflict and not shares:
        if old != revised:
            raise ValueError("无相关持仓的账本发生变化")
        return dict(unchanged=1), {}
    if prefix(old, cash.ex if conflict else swap.listing) != prefix(revised, cash.ex if conflict else swap.listing):
        raise ValueError("公告生效前的账本发生变化")
    current = revised["orders"]
    credits = [e for e in current if e["day"] == cash.ex and e["code"] == cash.code and e["kind"] == "MATCH"]
    swaps = [e for e in current if e["kind"] == "EXCHANGE"]
    if len(credits) != int(conflict) or len(swaps) != int(shares > 0):
        raise ValueError("冲突、登记持仓与修订记录未逐笔匹配")
    detail = {}
    if conflict:
        held = issues.holdings(old["orders"], cash.record)[cash.code]
        credited = verify.cents(credits[0]["credited"])
        if held <= 0 or credited != (held*133169*4 + 2500)//5000:
            raise ValueError("特别分红的登记股数与应收不符")
        detail.update(cashShares=held, creditCents=credited)
    if shares:
        award = swaps[0]
        qty = (shares*4376 + (9999 if mode == "extra" else 0))//10000
        if (award["surrendered"] != shares or award["issued"] != qty
                or verify.cents(award["carried"]) != 1306*shares):
            raise ValueError("换入股数或冻结估值不符")
        sells = [e for e in current if e["code"] == swap.target and e["kind"] == "SELL"
                 and e["day"] >= swap.listing and e["filled"]]
        detail.update(surrendered=shares, issued=qty, writtenDown=lost, carriedCents=1306*shares,
                      sales=[dict(day=e["day"], quantity=e["filled"], grossCents=verify.cents(e["gross"]),
                                  feeCents=verify.cents(e["fee"])) for e in sells])
    return dict(changed=1, conflicts=int(conflict), deliveries=int(shares > 0), losses=int(lost)), detail


def reconcile(old, new, mode):
    counts, details = Counter(), []
    for rule, paths in new.items():
        for case, book in paths.items():
            extra, data = compare(old[rule][case], book, mode)
            counts.update(extra)
            if data:
                details.append(dict(rule=rule, case=case, **data))
            issues.rights(book["orders"])
    return counts, details
