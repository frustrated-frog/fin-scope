"""Fill missing research windows with unadjusted five-minute observations; no forward orders."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from ..providers.baostock_minutes import BaostockMinuteHistoryProvider
from ..providers.base import ProviderError
from .alpha_daily import get, save


def collect(root):
    file = root / "alpha-opportunity-minutes.json"
    cache = get(file, {})

    def fetch(row):
        k = row["day"] + "/" + row["code"]
        if k in cache:
            return k, None
        at = datetime.fromisoformat(row["day"] + "T10:30")
        code = row["code"]
        try:
            bars = BaostockMinuteHistoryProvider().fetch(
                code + (".SH" if code.startswith("6") else ".SZ"), at, start=at.date()
            )
        except ProviderError:
            return k, None
        return k, [
            (b.ended_at.isoformat(), b.model_dump(exclude={"ended_at"}))
            for b in bars
            if b.amount and b.volume
        ]

    with ThreadPoolExecutor(max_workers=4) as pool:
        for k, result in pool.map(
            fetch, get(root / "alpha-opportunity-study-v2.json")["rows"]
        ):
            if result:
                cache[k] = result
                save(file, cache)


if __name__ == "__main__":
    collect(Path("data"))
