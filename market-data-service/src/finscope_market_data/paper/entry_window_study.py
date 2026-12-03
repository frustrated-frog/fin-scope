"""Matched entry timing ablation on already closed V1 research trades, never a forward ledger."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3
from statistics import fmean
from types import SimpleNamespace

from ..providers.baostock_minutes import BaostockMinuteHistoryProvider
from ..providers.base import ProviderError
from .alpha_daily import get, save
from .engine import execute, new_book

FILE = "alpha-entry-window-v1.json"
POLICIES = {"a03": "A03", "rev2": "A06", "event": "A07"}
WINDOWS = {"A03": ("09:55", "10:20"), "A06": ("09:45", "10:15"), "A07": ("09:45", "10:10")}
CACHE = "alpha-entry-window-bars.json"


def closed_trips(orders):
    open_orders = {}
    for order in orders:
        if order.get("action") != "成交":
            continue
        code = order["code"]
        if order["side"] == "BUY":
            open_orders[code] = order
        else:
            entry = open_orders.pop(code, None)
            if entry and order["quantity"] == entry["quantity"] and entry["available"][:10] < order["available"][:10]:
                yield entry, order


def historical_bars(db, code, day):
    symbol = code + (".SH" if code.startswith("6") else ".SZ")
    rows = db.execute(
        """SELECT payload FROM overnight_historical_minute
           WHERE code=? AND ended_at>=? AND ended_at<? ORDER BY ended_at""",
        (symbol, day, day + "Z"),
    )
    series = {}
    for payload, in rows:
        row = json.loads(payload)
        if row.get("volume") and row["high"] > row["low"]:
            series[datetime.fromisoformat(row["ended_at"])] = SimpleNamespace(**row)
    return series


def confirmation(family, series, first_at):
    first = series.get(first_at)
    if not first:
        return None
    day = first_at.date().isoformat()
    earliest, latest = WINDOWS[family]
    for at, bar in series.items():
        if not day + "T" + earliest <= at.isoformat() <= day + "T" + latest + ":00":
            continue
        previous = series.get(at - timedelta(minutes=5))
        if not previous:
            continue
        if family == "A03" and first.close <= bar.close <= first.open * 1.02:
            return at
        if family == "A06" and bar.close > previous.high and bar.close <= first.open * 1.03:
            return at
        if family == "A07" and first.close <= bar.close <= first.open * 1.02 and bar.close >= bar.open:
            return at
    return None


def completed(family, series, first_at):
    end = datetime.fromisoformat(first_at.date().isoformat() + "T" + WINDOWS[family][1])
    window = [first_at + timedelta(minutes=i) for i in range(0, int((end - first_at).total_seconds() // 60) + 1, 5)]
    return all(at in series for at in window)


def stock_bars(db, cache, code, day):
    stored = cache.get(day + "/" + code)
    if stored:
        return {datetime.fromisoformat(row["ended_at"]): SimpleNamespace(**row)
                for row in stored if row.get("volume") and row["high"] > row["low"]}
    return historical_bars(db, code, day)


def complete_archives(root, db, archive, cache):
    targets = set()
    for rows in archive["results"].values():
        for row in rows:
            if row["capital"] != 10000 or row["key"] not in POLICIES:
                continue
            for buy, sell in closed_trips(row["orders"]):
                code = buy["code"]
                day, last = buy["available"][:10], sell["available"][:10]
                start = datetime.fromisoformat(buy["available"]) + timedelta(minutes=5)
                if not completed(POLICIES[row["key"]], stock_bars(db, cache, code, day), start):
                    targets.add((code, day))
                if datetime.fromisoformat(sell["available"]) + timedelta(minutes=5) not in stock_bars(db, cache, code, last):
                    targets.add((code, last))

    def load(item):
        code, day = item
        until = datetime.fromisoformat(day + "T11:30")
        symbol = code + (".SH" if code.startswith("6") else ".SZ")
        try:
            rows = BaostockMinuteHistoryProvider().fetch(symbol, until, start=until.date())
        except (ProviderError, ValueError):
            return day + "/" + code, []
        return day + "/" + code, [row.model_dump(mode="json") for row in rows]

    with ThreadPoolExecutor(max_workers=4) as executor:
        for key, rows in executor.map(load, sorted(targets)):
            if rows:
                cache[key] = rows
                save(root / CACHE, cache)


def round_trip(capital, original, closing, buy_bar, sell_bar, release, buy_at, sell_at):
    book = new_book(capital)
    buy = dict(code=original["code"], side="BUY", budget=capital, available=release.isoformat())
    entry = execute(book, buy, buy_bar, buy_at)
    if entry["action"] != "成交":
        return None
    sell = dict(code=closing["code"], side="SELL", available=(sell_at - timedelta(minutes=5)).isoformat())
    exit_ = execute(book, sell, sell_bar, sell_at)
    if exit_["action"] != "成交" or book["positions"]:
        return None
    return (book["cash"] - capital) / capital


def compare(family, orders, db, cache=None):
    cache = cache or {}
    missed = Counter()
    cases = []
    for buy, sell in closed_trips(orders):
        release = datetime.fromisoformat(buy["available"])
        first_at = release + timedelta(minutes=5)
        sell_at = datetime.fromisoformat(sell["available"]) + timedelta(minutes=5)
        entry = stock_bars(db, cache, buy["code"], release.date().isoformat())
        exit_ = stock_bars(db, cache, buy["code"], sell_at.date().isoformat()).get(sell_at)
        if first_at not in entry or not exit_:
            missed["缺开盘或共同退出行情"] += 1
            continue
        base = round_trip(buy["budget"], buy, sell, entry[first_at], exit_, release, first_at, sell_at)
        if base is None:
            missed["开盘对照无法完成交易"] += 1
            continue
        if not completed(family, entry, first_at):
            missed["缺后续确认窗口"] += 1
            continue
        at = confirmation(family, entry, first_at)
        if at is None:
            cases.append(dict(day=release.date().isoformat(), code=buy["code"], opening=base, alternative=0., entered=False))
            continue
        # The signal is known after the close. The next executable open must be strictly later.
        target = at + timedelta(minutes=10)
        bar = entry.get(target)
        if not bar:
            missed["缺确认后的执行行情"] += 1
            continue
        delayed = round_trip(buy["budget"], buy, sell, bar, exit_, at + timedelta(seconds=1), target, sell_at)
        if delayed is None:
            missed["确认组未完成交易"] += 1
        else:
            cases.append(dict(day=release.date().isoformat(), code=buy["code"], opening=base,
                              alternative=delayed, entered=True, decision=at.isoformat(), barEnd=target.isoformat()))
    return dict(
        covered=len(cases), entered=sum(r["entered"] for r in cases), excluded=dict(missed),
        openingNet=fmean(r["opening"] for r in cases) if cases else None,
        alternativeNet=fmean(r["alternative"] for r in cases) if cases else None,
        difference=fmean(r["alternative"] - r["opening"] for r in cases) if cases else None,
        cases=cases,
    )


def run(root, *, fill=False):
    archive = get(root / "alpha-mechanisms.json")
    if not archive:
        raise ValueError("缺少冻结 V1 开发及检验订单")
    with closing(sqlite3.connect((root / "overnight-research.db").resolve().as_uri() + "?mode=ro", uri=True)) as db:
        cache = get(root / CACHE, {})
        if fill:
            complete_archives(root, db, archive, cache)
        results = {
            phase: {POLICIES[r["key"]]: compare(POLICIES[r["key"]], r["orders"], db, cache)
                    for r in rows if r["key"] in POLICIES and r["capital"] == 10000}
            for phase, rows in archive["results"].items()
        }
    result = dict(start=archive["start"], split=archive["split"], end=archive["end"], results=results,
                  scope="仅使用已结束的 V1 原入选交易，比较固定入场规则与共同退出，非组合收益；A07 为已知事件后的价格确认")
    save(root / FILE, result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fill", action="store_true", help="补取对应个股日期的未复权历史分钟")
    study = run(Path("data"), fill=parser.parse_args().fill)
    print(json.dumps({k: {n: {i: j for i, j in v.items() if i != "cases"} for n, v in rows.items()}
                      for k, rows in study["results"].items()}, ensure_ascii=False))
