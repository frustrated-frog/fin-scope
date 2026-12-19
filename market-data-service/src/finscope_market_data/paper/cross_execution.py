"""Raw, next-open historical execution of frozen cross-sectional decisions."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, time
from functools import cached_property
import json
from math import isfinite
import sqlite3
from statistics import fmean
from types import SimpleNamespace

from ..forecast.trading_calendar import consecutive_observed_sessions
from ..providers.base import ProviderError
from ..providers.tdx_package import TdxDailyPackageService
from ..research_panel import stock_key
from . import cross_live, research_rights
from .alpha_tape import RawTape
from .cross_screen import volatility
from .engine import SHANGHAI, new_book


class ArchivedTape:
    """Use recorded unadjusted bars, optionally filling missing research data with BaoStock."""
    def __init__(self, root, first, last):
        self.root = root
        self.first, self.last = first, last
        self.data, self.rights, self.errors = {}, {}, {}
        self.archive = root / "overnight-research.db"
        self.snapshots = root / "market-data-snapshots.db"

    @cached_property
    def raw(self):
        # Rights-only readers must not create the minute archive directory.
        return RawTape(self.root, self.first, self.last)

    @staticmethod
    def read(path):
        return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=15))

    def accepts_verification(self, symbol, received, record):
        return record.get("status") == "COVERED"

    def snapshot_actions(self, code, scope, entry):
        bounds = scope.split("|")
        if (len(bounds) == 2 and entry.get("quality_status") in ("FRESH_PRIMARY", "FRESH_FALLBACK")
                and entry.get("data")):
            return (*bounds, entry["data"]["items"], set())
        return None

    def load(self, code, *, include_prices=True):
        prices, rights, distributions = {}, [], []
        symbol = code + (".SH" if code.startswith("6") else ".SZ")
        if self.archive.is_file():
            with self.read(self.archive) as db:
                for table in (("overnight_historical_minute", "overnight_minute") if include_prices else ()):
                    for stamp, payload in db.execute(f"""SELECT ended_at,payload FROM {table}
                       WHERE code=? AND ended_at BETWEEN ? AND ? AND substr(ended_at,12,8) IN ('09:35:00','15:00:00')""",
                                                      (symbol, self.first, self.last + "Z")):
                        price = json.loads(payload)
                        day = prices.setdefault(stamp[:10], {})
                        if stamp[11:16] == "15:00" and price.get("close", 0.) > 0:
                            day.setdefault("close", price["close"])
                        elif stamp[11:16] == "09:35" and valid_open(price):
                            day.setdefault("first", price)
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='overnight_action_verification'").fetchone():
                    for received, payload in db.execute("""SELECT received_at,payload FROM overnight_action_verification
                            WHERE code=? ORDER BY received_at DESC""", (symbol,)):
                        row = json.loads(payload)
                        if self.accepts_verification(symbol, received, row):
                            rights.append((row["fromDate"], row["throughDate"], None, set(row["exDates"])))
                            for item in row.get("dividends", []):
                                ex = item["ex_date"]
                                if ex in row["exDates"] and row["fromDate"] <= ex <= row["throughDate"]:
                                    distributions.append(item)
        if self.snapshots.is_file():
            with self.read(self.snapshots) as db:
                for scope, payload in db.execute("""SELECT request_scope,payload_json FROM market_data_scoped_snapshot
                    WHERE capability='CORPORATE_ACTIONS' AND symbol_key=? ORDER BY updated_at DESC""", (stock_key(code),)):
                    window = self.snapshot_actions(code, scope, json.loads(payload))
                    if window is not None:
                        rights.append(window)
        windows = self.raw.directory.glob(code + "-????-??-??-????-??-??.json") if include_prices else ()
        for path in sorted(windows):
            if path.name[7:17] > self.last or path.name[18:28] < self.first:
                continue
            for date_key, bar in json.loads(path.read_bytes()).items():
                if self.first <= date_key <= self.last:
                    row = prices.setdefault(date_key, {})
                    for key, value in bar.items():
                        row.setdefault(key, value)
        # Keep detailed primary snapshots first. A fallback covers only its own verified ex-date.
        for day in {d["ex_date"] for d in distributions}:
            details = [d for d in distributions if d["ex_date"] == day]
            complete_cash_date(rights, day, details)
            rights.append((day, day, details, set()))
        return prices, rights

    def warm(self, required, fill=False):
        for code in sorted(required.keys() - self.data.keys()):
            self.data[code], self.rights[code] = self.load(code)
        if not fill:
            return
        missing = {
            code: [d for d in days if not {"first", "close"} <= self.data[code].get(d, {}).keys()]
            for code, days in required.items()
        }
        missing = {code: days for code, days in missing.items() if days}
        if not missing:
            return

        def fetch(code):
            days = missing[code]
            # Request only the still-uncovered portion of this instrument's evaluation span.
            tape = RawTape(self.root, min(days), max(days))
            try:
                return code, tape.load(code), tape.errors.get(code)
            except (OSError, ValueError, RuntimeError) as exc:
                return code, {}, type(exc).__name__

        def collect(result):
            for code, days, error in result:
                if error:
                    self.errors[code] = error
                else:
                    self.errors.pop(code, None)
                for d, row in days.items():
                    known = self.data[code].setdefault(d, {})
                    for field, value in row.items():
                        known.setdefault(field, value)

        with ThreadPoolExecutor(max_workers=4) as pool:
            collect(pool.map(fetch, sorted(missing)))
        transient = [c for c in missing if self.errors.get(c) in ("TIMEOUT", "HISTORY_UNAVAILABLE")]
        if transient:
            with ThreadPoolExecutor(max_workers=2) as pool:
                collect(pool.map(fetch, sorted(transient)))

    def closes(self, day, codes):
        result = {}
        for c in codes:
            value = self.data.get(c, {}).get(day, {}).get("close")
            if isinstance(value, (int, float)) and isfinite(value) and value > 0:
                result[c] = SimpleNamespace(close=value)
        return result

    def warm_closes(self, required, signal_days):
        missing = {
            day: {code for code, days in required.items() if day in days and not self.closes(day, (code,))}
            for day in signal_days
        }
        dates = {day: codes for day, codes in missing.items() if codes}
        if not dates:
            return 0
        source = TdxDailyPackageService(self.root / "paper-cross-close-packages", a_shares_only=True)
        filled = 0
        for day, codes in sorted(dates.items()):
            try:
                records = source.fetch(date.fromisoformat(day))
            except (ProviderError, OSError):
                continue
            for row in records:
                code = row.symbol.code
                if code in codes and row.symbol.market.value in ("SH", "SZ") and row.volume > 0 and row.amount > 0:
                    self.data[code].setdefault(day, {})["close"] = row.close
                    filled += 1
        return filled

    def openings(self, day, codes):
        out = {}
        for c in codes:
            row = self.data.get(c, {}).get(day, {}).get("first")
            if row and valid_open(row):
                out[c] = SimpleNamespace(**{k: row[k] for k in ("open", "high", "low", "close", "volume")})
        return out

    def actions(self, code, day):
        covered = False
        event_date = False
        for first, last, items, ex_dates in self.rights.get(code, ()):
            if first <= day <= last:
                covered = True
                if items is not None:
                    due = [item for item in items if item["ex_date"] == day]
                    if due:
                        return due
                elif day in ex_dates:
                    event_date = True
        # An ex-date without verified terms must not become a zero dividend.
        return [] if covered and not event_date else None


def complete_cash_date(rights, day, details):
    """Enrich only an undisputed, cash-only distribution. Never derive payment from ex-date."""
    payments = {d.get("pay_date") for d in details}
    if len(payments) != 1 or not all(payments):
        return
    primary = [item for first, last, items, _ in rights if first <= day <= last
               for item in items or [] if item["ex_date"] == day]
    if not primary or any(item.get("pay_date") and item["pay_date"] not in payments for item in primary):
        return
    records = primary + details
    if any(not research_rights.valid_terms(item) or item.get("per_share_bonus") or item.get("allotment_ratio")
           or not item["dividend_per_share"] for item in records):
        return
    if len({item["dividend_per_share"] for item in records}) == 1:
        for item in primary:
            item["pay_date"] = details[0]["pay_date"]


def valid_open(row):
    fields = (row.get("low"), row.get("open"), row.get("close"), row.get("high"), row.get("volume"))
    if not all(isinstance(x, (int, float)) and isfinite(x) for x in fields):
        return False
    low, opening, close, high, volume = fields
    return 0 < low <= min(opening, close) <= max(opening, close) <= high and volume > 0


def needs(sample):
    days = [p[0] for p in sample["curve"]]
    active = {}
    for day, pair in sample["decisions"].items():
        for weights in pair:
            for code in weights or {}:
                active.setdefault(code, day)
    # Positions can persist if a sale or valuation is unavailable.
    return {code: [day for day in days if day >= start] for code, start in active.items()}


def missing_openings(results):
    required = {}
    for result in results:
        for order in result["orders"] + result["controlOrders"]:
            if order["action"] == "未成交" and order["reason"] == "该股票行情缺失":
                required.setdefault(order["code"], set()).add(order["at"][:10])
    return required


def losses(book, day, tape):
    research_rights.capture(book, day)
    for claim in book["entitlements"].values():
        if claim["day"] != day:
            continue
        events = tape.actions(claim["code"], day)
        research_rights.merge(claim, events)
    research_rights.apply(book, day)


def replay(panel, sample, tape, capital, *, attribution=None, opening_match=None, target_match=None, on_close=None):
    days = [p[0] for p in sample["curve"]]
    books = [new_book(capital), new_book(capital)]
    diagnostics = [Counter(), Counter()]
    deviations = [[], []]
    events = [[], []]
    lot_decisions = [[], []]
    curve = []
    exposures = [[], []]
    matcher = opening_match or cross_live.match_open
    retries = [{}, {}]
    plan_day = None
    retry_day = None
    for day in days:
        today = date.fromisoformat(day)
        opening = datetime.combine(today, time(9, 35), SHANGHAI)
        close_at = datetime.combine(today, time(15), SHANGHAI)
        for i, book in enumerate(books):
            trades = []
            losses(book, day, tape)
            fresh = plan_day == day and book.get("crossPlan", {}).get("day") == day
            if target_match and (fresh or (retry_day == day and retries[i])):
                target = book["crossTargets"]
                raw = tape.openings(day, target.keys() | book["positions"].keys() | retries[i].keys())
                trades, retained = target_match(book, target, raw, opening, None if fresh else retries[i])
                lot_decisions[i].extend(book.pop("lotDecisions", []))
                retries[i] = retained if fresh else {}
                if not fresh:
                    diagnostics[i]["retryOrders"] += len(trades)
                for e in trades:
                    events[i].append(dict(e, at=e["available"]))
                    diagnostics[i]["requestedOrders"] += 1
                    diagnostics[i]["openingQuotes"] += e["code"] in raw
                    diagnostics[i]["requestedShares"] += e["quantityRequested"] or 0
                    diagnostics[i]["filledShares"] += e.get("quantity", 0)
                    diagnostics[i][e["fillStatus"]] += 1
                    if e["action"] != "成交":
                        diagnostics[i][e["reason"]] += 1
            elif not target_match and plan_day == day:
                codes = {order["code"] for order in book["pending"]}
                raw = tape.openings(day, codes | book["positions"].keys())
                diagnostics[i]["openingQuotes"] += len(codes & raw.keys())
                diagnostics[i]["requestedOrders"] += len(book["pending"])
                point = matcher(book, raw, opening, opening, capital)
                trades = point["events"]
                for e in trades:
                    events[i].append(dict(e, at=point["at"]))
                    if e["action"] != "成交":
                        diagnostics[i][e["reason"]] += 1
            closing = cross_live.settle(book, tape.closes(day, book["positions"]), close_at, capital, panel.index[day])
            if attribution is not None:
                attribution.record(i, day, book, closing, trades)
            diagnostics[i]["heldMarks"] += len(book["positions"])
            if (opening_match or target_match) and not closing["stale"] and book["equity"] > 0:
                exposures[i].append((book["equity"] - book["cash"] - book.get("dividendReceivable", 0)) / book["equity"])
            diagnostics[i]["staleMarks"] += len(closing["stale"])
            diagnostics[i]["unresolvedActionDays"] += sum(research_rights.incomplete(claim) for claim in book["entitlements"].values()
                                                         if claim["day"] == day)
            if book.get("crossPlan", {}).get("day") == day and not closing["stale"]:
                deviations[i].append(cross_live.target_deviation(book))
        curve.append([day, *(b["equity"] / capital for b in books)])
        if target_match and plan_day == day:
            retry_day = None
            if day != days[-1] and consecutive_observed_sessions(today, date.fromisoformat(days[len(curve)])):
                retry_day = days[len(curve)]
        plan_day = None
        if on_close:
            pair = on_close(day, close_at, books)
            if pair is not None:
                sample["decisions"][day] = pair
        decisions = sample["decisions"].get(day)
        if not decisions or day == days[-1]:
            continue
        next_day = date.fromisoformat(days[len(curve)])
        if not consecutive_observed_sessions(today, next_day):
            continue
        plan_day = str(next_day)
        for i, (book, weights) in enumerate(zip(books, decisions)):
            if weights is None:
                continue
            if target_match:
                retries[i] = {}
                book["crossTargets"] = weights
                book["crossPlan"] = {"day": plan_day}
                diagnostics[i]["targets"] += len(weights)
                continue
            codes = weights.keys() | book["positions"].keys()
            cross_live.plan_weights(book, tape.closes(day, codes), day, next_day, weights, capital,
                                    close_at, close_at, track=True)
            for key in ("targets", "belowLot", "missingRaw"):
                diagnostics[i][key] += book["crossPlan"][key]
    result = [metrics(book, counts, drift, capital) for book, counts, drift in zip(books, diagnostics, deviations)]
    if target_match:
        for row, count in zip(result, diagnostics):
            row["completion"] = dict(fullOrders=count["FILLED"], partialOrders=count["PARTIAL"],
                                     unfilledOrders=count["UNFILLED"], retryOrders=count["retryOrders"],
                                     sharesRequested=count["requestedShares"], sharesFilled=count["filledShares"])
            for key in ("FILLED", "PARTIAL", "UNFILLED", "retryOrders", "requestedShares", "filledShares"):
                row["rejected"].pop(key, None)
    if opening_match or target_match:
        for row, values, index in zip(result, exposures, (1, 2)):
            peak = 1.
            drawdown = 0.
            for point in curve:
                peak = max(peak, point[index])
                drawdown = max(drawdown, 1 - point[index] / peak)
            row.update(meanExposure=fmean(values) if values else None,
                       exposureDays=len(values), maximumDrawdown=drawdown if row["net"] is not None else None)
    variation = volatility(curve)
    for row, key in zip(result, ("dailyVolatility", "baselineDailyVolatility")):
        if row["net"] is None:
            variation[key] = None
    return dict(start=days[0], end=days[-1], days=len(days), capital=capital, strategy=result[0], control=result[1],
                benchmark=panel.index[days[-1]] / panel.index[days[0]] - 1, curve=curve, orders=events[0],
                controlOrders=events[1], **({"lotDecisions": lot_decisions} if any(lot_decisions) else {}),
                indexCurve={day: panel.index[day] / panel.index[days[0]] for day in days},
                **variation)


def metrics(book, counts, drift, capital):
    unseen = (counts["requestedOrders"] and not counts["openingQuotes"]
              or counts["targets"] and counts["targets"] == counts["missingRaw"])
    return dict(net=None if unseen and not book["fills"] else book["equity"] / capital - 1,
                fees=book["fees"], fills=book["fills"], holdings=len(book["positions"]),
                observedOpening=counts["openingQuotes"], requested=counts["requestedOrders"],
                staleMarks=counts["staleMarks"], heldMarks=counts["heldMarks"],
                unresolvedActionDays=counts["unresolvedActionDays"],
                belowLot=counts["belowLot"], missingRaw=counts["missingRaw"], targets=counts["targets"],
                meanDeviation=fmean(d["deviation"] for d in drift) if drift else None,
                averageTargetHeld=fmean(d["targetHeld"] for d in drift) if drift else None,
                rejected={k:v for k,v in counts.items() if k not in (
                    "openingQuotes", "requestedOrders", "staleMarks", "heldMarks", "unresolvedActionDays",
                    "belowLot", "missingRaw", "targets")})
