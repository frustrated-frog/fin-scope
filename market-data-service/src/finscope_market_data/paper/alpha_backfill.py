"""Recover only the four five-minute bars required by each missing filing event."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from ..providers.baostock_minutes import BaostockMinuteHistoryProvider


def supplemental_window(bars, daily_open):
    if len(bars) != 4 or abs(bars[0]["open"] / daily_open - 1) > 0.01:
        return None, None
    if any(b["volume"] <= 0 or b["amount"] <= 0 for b in bars):
        return None, None
    scale = daily_open / bars[0]["open"]
    b = bars[-1]
    return bars[2]["close"] > bars[0]["open"], SimpleNamespace(
        volume=b["volume"], **{k: b[k] * scale for k in ("open", "high", "low")}
    )


def fetch(item):
    key, price = item
    day, code = key.split("/")
    try:
        at = datetime.fromisoformat(day + "T09:50")
        bars = BaostockMinuteHistoryProvider().fetch(
            code + (".SH" if code.startswith("6") else ".SZ"), at, start=at.date()
        )
        window = [
            b.model_dump(mode="json")
            for b in bars
            if b.ended_at.strftime("%H:%M") in ("09:35", "09:40", "09:45", "09:50")
        ]
        if supplemental_window(window, price)[0] is not None:
            return key, window
    except Exception as exc:
        return key, type(exc).__name__
    return key, None


def backfill(root):
    from .alpha_trials import Panel, baseline
    from .alpha_daily import save, get

    p = Panel(root)
    pending = sorted(p.missing_openings.items())
    path = root / "alpha-openings.json"
    cache = get(path, {})
    failures = 0
    with ThreadPoolExecutor(max_workers=3) as executor:
        for i in range(0, len(pending), 9):
            batch = list(executor.map(fetch, pending[i : i + 9]))
            for key, result in batch:
                if isinstance(result, list):
                    cache[key] = result
            save(path, cache)
            print("requested", i + len(batch), "recovered", len(cache), flush=True)
            failures = failures + 1 if all(isinstance(r, str) for _, r in batch) else 0
            if failures >= 2:
                break
    revised = baseline(Panel(root))
    save(root / "alpha-revised.json", revised)
    return revised


if __name__ == "__main__":
    backfill(Path("data"))
