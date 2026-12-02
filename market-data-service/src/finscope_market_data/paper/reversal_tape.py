"""Bounded collection of unadjusted, full-session bars for held and candidate stocks."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path
from ..providers.baostock_minutes import BaostockMinuteHistoryProvider
from ..providers.base import ProviderError
from .alpha_daily import get, save
from .opportunity_study import FILE


def collect(root):
    study = get(root / FILE)
    directory = root / "reversal-bars"
    directory.mkdir(exist_ok=True)
    required = {}
    for row in study["rows"]:
        required.setdefault(row["code"], set()).add(row["day"])

    def acquire(code, dates):
        path = directory / (code + ".json")
        if path.exists():
            return
        start = datetime.fromisoformat(min(dates)) - timedelta(days=10)
        end = min(
            datetime.fromisoformat(study["end"]),
            datetime.fromisoformat(max(dates)) + timedelta(days=24),
        )
        ticker = code + (".SH" if code.startswith("6") else ".SZ")
        result = {}
        try:
            bars = BaostockMinuteHistoryProvider().fetch(
                ticker, end.replace(hour=15), start=start.date()
            )
        except ProviderError:
            return
        for b in bars:
            if b.volume and b.amount:
                result.setdefault(str(b.ended_at.date()), []).append(
                    [
                        b.ended_at.strftime("%H:%M"),
                        b.open,
                        b.high,
                        b.low,
                        b.close,
                        b.volume,
                    ]
                )
        save(path, result)

    with ThreadPoolExecutor(max_workers=5) as pool:
        tasks = [pool.submit(acquire, c, ds) for c, ds in required.items()]
        for task in as_completed(tasks):
            task.result()
    print(
        "完整分钟档案",
        len(list(directory.glob("*.json"))),
        "/",
        len(required),
        flush=True,
    )


if __name__ == "__main__":
    collect(Path("data"))
