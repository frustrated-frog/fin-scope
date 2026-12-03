"""Observed post-rejection price moves, with no synthetic fills or reconstructed signal time."""
from ..forecast.trading_calendar import next_session
from .engine import valid_bar


def observe(book, point, history, at):
    now = at.isoformat()
    day = str(at.date())
    pending = book.get("missedEntries", {})
    settled = []
    for key, old in list(pending.items()):
        if day < old["due"]:
            continue
        if day == old["due"] and at.strftime("%H:%M") != "15:00":
            continue
        code = old["code"]
        seq = history.get(code)
        window = book.get("actionWindows", {}).get(code, {})
        verified = (window.get("through", "") >= day and window.get("from", "") <= old["observedAt"][:10]
                    and window.get("exDate", "") <= old["observedAt"][:10])
        bar = seq[-1] if seq else None
        usable = day == old["due"] and verified and bar and bar.observed_at == at and valid_bar(bar)
        settled.append(dict(**old, settledAt=now, nextCloseMove=bar.close / old["mark"] - 1 if usable else None))
        del pending[key]

    following = next_session(at.date())
    for event in point.get("events", []):
        code = event["code"]
        seq = history.get(code)
        if not following or event["side"] != "BUY" or event["action"] != "未成交" or not seq:
            continue
        bar = seq[-1]
        if bar.observed_at != at or not valid_bar(bar):
            continue
        pending.setdefault(day + "/" + code, dict(
            code=code, observedAt=now, mark=bar.close, due=str(following), reason=event.get("reason"),
        ))
    book["missedEntries"] = pending
    if settled:
        point["missedEntryOutcomes"] = settled
