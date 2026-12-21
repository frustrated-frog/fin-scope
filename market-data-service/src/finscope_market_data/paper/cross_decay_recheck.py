"""Reconciliation against locally archived corporate action evidence.

No network calls, reruns of a decision, updates to a paper book, or changes to the original admission record.
"""

from datetime import date, datetime, timedelta
from functools import lru_cache
from threading import Lock

from pydantic import ValidationError

from ..models import CorporateActionsData, DataCapability, DataEnvelope, StockSymbol
from ..providers.baostock_actions import BaostockActionProvider
from ..providers.base import ProviderError
from ..providers.tdx_package import TdxDailyPackageService
from . import action_history
from . import cross_position_rebuild as positions
from . import cross_regime_report as regimes
from .cross_execution import ArchivedTape, complete_cash_date
from .cross_trial_tape import verified_action_windows
from .engine import SHANGHAI

# Bounded reuse across neighbouring studies. Keep prices only, never a decision or an eligibility result.
PRICE_LOCK = Lock()


@lru_cache(maxsize=80)
def closes(path, day, file_id):
    prices = TdxDailyPackageService.parse_traded_closes(path.read_bytes(), date.fromisoformat(day))
    return prices["SH"] | prices["SZ"]


class DailyPrices:
    def __init__(self, root):
        self.directory = root / "paper-cross-daily-packages"

    def get(self, day, default):
        path = self.directory / (day.replace("-", "") + ".zip")
        if not path.is_file():
            return default
        with PRICE_LOCK:
            info = path.stat()
            return closes(path, day, (info.st_ino, info.st_mtime_ns, info.st_size))


class ReviewTape(ArchivedTape):
    """Use full history only as evidence of an empty ex-date. It cannot clear a known or disputed event."""

    def __init__(self, root, dates, scope, store, cutoff):
        super().__init__(root, dates[0], dates[-1])
        self.scope = tuple(scope)
        self.store = store
        self.cutoff = cutoff
        self.histories = {}
        self.other_histories = {}
        self.announced = set()
        self.checked_days = set()
        self.full_days = set()

    def accepts_verification(self, symbol, received, record):
        if (
            not super().accepts_verification(symbol, received, record)
            or record.get("instrumentCode") != symbol
            or record.get("source") != BaostockActionProvider.source
            or record.get("receivedAt") != received
        ):
            return False
        # The overnight service writes its Shanghai clock without an offset.
        stamp = datetime.fromisoformat(received)
        stamp = stamp.astimezone(SHANGHAI) if stamp.tzinfo else stamp.replace(tzinfo=SHANGHAI)
        first, last = record["fromDate"], record["throughDate"]
        return (
            stamp <= self.cutoff
            and date.fromisoformat(first) <= date.fromisoformat(last) < stamp.date()
            and isinstance(record["exDates"], list)
            and all(first <= d <= last for d in record["exDates"])
            and all(item["ex_date"] in record["exDates"] for item in record.get("dividends", []))
        )

    def verified(self, item, symbol):
        if not item or item.capability != DataCapability.CORPORATE_ACTIONS:
            return None
        history = action_history.verified_history(item, symbol)
        return history if history and history.received <= self.cutoff else None

    def snapshot_actions(self, code, scope, entry):
        # An intraday capture cannot attest that the closing date has no distribution.
        start, _, end = scope.partition("|")
        try:
            first, last = date.fromisoformat(start), date.fromisoformat(end)
        except ValueError:
            return None
        if start != str(first) or end != str(last) or end < self.first or start > self.last:
            return None
        symbol = StockSymbol(code=code, market="SH" if code.startswith("6") else "SZ")
        try:
            history = self.verified(DataEnvelope[CorporateActionsData].model_validate(entry), symbol)
        except ValidationError as error:
            raise ValueError(f"{code} 权益快照格式无效") from error
        if not history:
            return None
        self.announced.update((day, code) for day in history.events if start <= day <= end)
        closed = history.received.date()
        if history.received.hour < 15:
            closed -= timedelta(days=1)
        through = min(last, closed)
        if through < first:
            return None
        return start, str(through), history.select(start, str(through)), set()

    def load(self, code, *, include_prices=False):
        # A dated trial that overlaps the research window may also contradict an apparent zero.
        _, rights = super().load(code, include_prices=False)
        for record in verified_action_windows(self.root, self.scope, code, include_exact=True):
            span = record["fromDate"], record["throughDate"]
            rights.append((*span, None, set(record["exDates"])))
            if span == self.scope:
                for day in record["exDates"]:
                    details = [item for item in record.get("dividends", []) if item["ex_date"] == day]
                    if details:
                        complete_cash_date(rights, day, details)
                        rights.append((day, day, details, set()))
        return {}, rights

    def full_history(self, code):
        if code not in self.histories:
            symbol = StockSymbol(code=code, market="SH" if code.startswith("6") else "SZ")
            capability = DataCapability.CORPORATE_ACTIONS
            try:
                # The router distinguishes omitted bounds from explicit None, both mean full history.
                candidates = [
                    self.verified(self.store.load_scoped(capability, symbol, scope), symbol)
                    for scope in ("None|None", "|")
                ]
                histories = sorted((h for h in candidates if h), key=lambda h: h.received, reverse=True)
                self.histories[code] = histories[0] if histories else None
                self.other_histories[code] = [h for h in histories[1:] if h != histories[0]]
            except ValidationError as error:
                raise ValueError(f"{code} 权益历史格式无效") from error
        return self.histories[code]

    def actions(self, code, day):
        events = super().actions(code, day)
        history = self.full_history(code)
        key = (day, code)
        self.checked_days.add(key)
        if events:
            self.verify_terms(code, day, history)
            for other in self.other_histories.get(code, []):
                self.verify_terms(code, day, other)
            return events
        reported = any(start <= day <= end and day in dates for start, end, _, dates in self.rights.get(code, ()))
        known_event = any(day in h.events for h in self.other_histories.get(code, []))
        if reported or key in self.announced or (history and day in history.events) or known_event:
            raise ValueError(f"{day} {code} 存在除权记录，缺少一致的权益条款")
        if events is None:
            if not history or not history.evidence(day, day):
                raise ValueError(f"{day} {code} 缺少该日有效的权益记录")
            self.full_days.add(key)
        return []

    def verify_terms(self, code, day, history):
        known = []
        for start, end, items, dates in self.rights.get(code, ()):
            if not start <= day <= end:
                continue
            due = [e for e in items or () if e["ex_date"] == day]
            if not due and day not in dates:
                raise ValueError(f"{day} {code} 归档除权日冲突")
            known.extend(due)
        if history and history.evidence(day, day):
            if day not in history.events:
                raise ValueError(f"{day} {code} 归档权益与完整历史冲突")
            known.append(history.events[day])
        for field in ("dividend_per_share", "per_share_bonus", "allotment_ratio", "pay_date", "listing_date"):
            if len({e[field] for e in known if e.get(field) is not None}) > 1:
                raise ValueError(f"{day} {code} 归档权益条款冲突")


class EmptyDates:
    """Supplement absent daily coverage only. Never overwrite terms or infer a distribution."""

    def __init__(self, lab, days):
        self.tape = ReviewTape(lab.path.parent, days, (days[0], days[-1]), lab.index_store, datetime.now(SHANGHAI))
        self.confirmed = {}
        self.unresolved = []

    def __call__(self, code, day):
        if code not in self.tape.rights:
            self.tape.rights[code] = self.tape.load(code)[1]
        try:
            events = self.tape.actions(code, day)
        except ValueError:
            events = None
        if events != []:
            self.unresolved.append(f"{day}/{code}")
            return None
        history = self.tape.full_history(code)
        self.confirmed[f"{day}/{code}"] = (history.evidence(day, day) if history else None) or {
            "source": "ARCHIVE"
        }
        return []


def pending(sample):
    counts = [sample.get(side, {}).get("unresolvedActionDays") for side in regimes.SIDES]
    return all(type(n) is int and n >= 0 for n in counts) and any(counts)


def reconcile(lab, info, sample, phase, scope, unavailable, cutoff):
    """The candidate copy is private until every single daily balance on both arms has been reproduced."""
    original = [sample[side]["unresolvedActionDays"] for side in regimes.SIDES]
    if not scope or not all(scope) or not scope[0] <= sample["start"] < sample["end"] <= scope[1]:
        raise ValueError("缺少对应的研究日期范围")
    candidate = {**sample, **{side: {**sample[side], "unresolvedActionDays": 0} for side in regimes.SIDES}}
    execution = {phase: candidate, "unavailableDates": unavailable}
    days, _, events, _, _ = regimes.history(execution, phase, info["capital"])
    root = lab.path.parent
    tape = ReviewTape(root, days, scope, lab.index_store, cutoff)
    prices = DailyPrices(root)
    errors = []
    try:
        for index, side in enumerate(regimes.SIDES):
            tape.checked_days.clear()
            view = {
                **candidate,
                "strategy": candidate[side],
                "curve": [[r[0], r[index + 1], r[index + 1]] for r in sample["curve"]],
            }
            try:
                marks = positions.rebuild(view, events[index], tape, prices, exact_equity=True)
            except ValueError as error:
                leg = "主策略" if index == 0 else "对照"
                errors.append(f"{leg} {error}")
                continue
            if len(tape.checked_days) < original[index]:
                raise ValueError("原未核次数超过前收实际持仓记录")
            if index == 0:
                if sample.get("positionLedger") is not None and marks != sample["positionLedger"]:
                    raise ValueError("补核与已归档的主策略持仓不一致")
                candidate["positionLedger"] = marks
    except ProviderError as error:
        raise ValueError("未复权收盘档案无法核验") from error
    if errors:
        raise ValueError("。".join(errors))
    details = {"original": original, "historyDays": len(tape.full_days), "asOf": cutoff.isoformat()}
    return candidate, details
