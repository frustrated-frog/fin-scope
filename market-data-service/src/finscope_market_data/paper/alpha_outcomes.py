"""Settle every dated forecast at its preset market reference, including untraded opportunities."""
from datetime import datetime
from statistics import fmean

from .engine import INTERVAL


def opening_reference(bar, at):
    if (bar.observed_at != at or not bar.volume or not bar.open or bar.high == bar.low
            or getattr(bar, "estimated_volume", False)):
        return None
    return bar.open


def reference(histories, code, at):
    bars = histories.get(code)
    return opening_reference(bars[-1], at) if bars else None


def capture_daily_references(book, histories, at):
    daily = book.get("dailyAlpha")
    if not daily or not daily.get("at"):
        return
    entry = datetime.fromisoformat(daily["at"]) + INTERVAL
    if entry > at:
        return
    refs = book.setdefault("dailyAlphaReferences", {})
    for code, signal in daily["signals"].items():
        if signal["id"] in refs:
            continue
        for bar in reversed(histories.get(code, ())):
            if bar.observed_at <= entry:
                price = opening_reference(bar, entry)
                if price is not None:
                    refs[signal["id"]] = price
                break


def update(book, point, histories, at):
    capture_daily_references(book, histories, at)
    pending = book.setdefault("alphaForecasts", {})
    selection = point.get("selection", {})
    signals = point.get("dailyAlpha", {}).get("signals", {})
    if "signalAt" not in selection and not signals:
        signals = selection.get("signals", {})
    if signals:
        members = {c: dict(expected=s["expectedExcess"], forecast=s["expectedReturn"], group=s["group"])
                   for c, s in signals.items() if s.get("expires")}
        if members:
            expiry = signals[next(iter(members))]["expires"]
            pending[at.isoformat()] = dict(entry=(at+INTERVAL).isoformat(),
                                           due=(datetime.fromisoformat(expiry)+INTERVAL).isoformat(), members=members)
    stamp = at.isoformat()
    closed = []
    for formed, cohort in list(pending.items()):
        realized = {}
        for c, obs in cohort["members"].items():
            window = book.get("actionWindows", {}).get(c, {})
            checked = obs.get("checked", formed[:10])
            if (window.get("through", "") >= stamp[:10] and window.get("from", stamp[:10]) <= checked
                    and window.get("exDate", "") < formed[:10]):
                obs["checked"] = stamp[:10]
            if stamp == cohort["entry"]:
                obs["entryPrice"] = reference(histories, c, at)
            if stamp != cohort["due"] or not obs.get("entryPrice") or obs.get("checked") != stamp[:10]:
                continue
            exit_price = reference(histories, c, at)
            if exit_price:
                realized[c] = exit_price / obs["entryPrice"] - 1
        if stamp < cohort["due"]:
            continue
        benchmark = fmean(realized.values()) if len(realized) >= 3 else None
        for c, obs in cohort["members"].items():
            gross = realized.get(c)
            closed.append(dict(code=c, formed=formed, due=cohort["due"], forecast=obs["forecast"],
                               expected=obs["expected"], gross=gross, matched=len(realized), eligible=len(cohort["members"]),
                               excess=gross-benchmark if gross is not None and benchmark is not None else None))
        del pending[formed]
    if closed:
        point["maturedAlpha"] = closed
