"""Research-only opening-price approximation from official unadjusted daily packages."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from math import isfinite
from time import monotonic
from types import SimpleNamespace

from ..providers.base import ProviderError
from ..providers.tdx_package import TdxDailyPackageService
from .cross_execution import ArchivedTape, complete_cash_date, needs, replay
from .engine import SLIPPAGE, execute_priced, money
from . import cross_targets

PARTICIPATION = 0.01
METHOD = "TDX_DAILY_OPEN_V1"


def daily_packages(root):
    return TdxDailyPackageService(root / "paper-cross-daily-packages", a_shares_only=True,
                                  max_packages=280, max_cache_bytes=840 * 1024**2)


class ResearchActions:
    """Supplement only held dates, outside the live ledger. Resolve each symbol at most once."""

    def __init__(self, lab, days, *, max_symbols=128, budget_seconds=180):
        from datetime import datetime
        from .cross_decay_recheck import ReviewTape
        from .engine import SHANGHAI
        from .cross_trial_tape import TrialDailyTape

        self.tape = ReviewTape(lab.path.parent, days, (days[0], days[-1]), lab.index_store, datetime.now(SHANGHAI))
        self.supplement = TrialDailyTape(lab.path.parent, days, {}, days[0], days[-1], True)
        self.remaining = max_symbols
        self.budget = budget_seconds
        self.confirmed = {}
        self.unresolved = set()

    def _verified(self, code, day):
        try:
            events = self.tape.actions(code, day)
            return None if self.missing_payment(events) else events
        except ValueError:
            # Missing, conflicting and incomplete evidence all leave the date unresolved.
            return None

    @staticmethod
    def missing_payment(events):
        return any(e.get("dividend_per_share") and not e.get("pay_date") for e in events or ())

    def complete_payment(self, code, day, known):
        """Preserve the primary entitlement. Only copy a corroborated cash payment date."""
        details = self(code, day)
        if details:
            enriched = [dict(event) for event in known]
            complete_cash_date([(day, day, enriched, set())], day, details)
            if not self.missing_payment(enriched):
                return enriched
        key = f"{day}/{code}"
        self.confirmed.pop(key, None)
        self.unresolved.add(key)
        return known

    def __call__(self, code, day):
        key = f"{day}/{code}"
        if key in self.unresolved:
            return None
        if code not in self.tape.rights:
            self.tape.rights[code] = self.tape.load(code)[1]
        events = self._verified(code, day)
        if events is None and self.remaining > 0 and self.budget > 0 and code not in self.supplement.checked:
            started = monotonic()
            self.remaining -= 1
            self.supplement.actions(code, day)
            self.budget -= monotonic() - started
            # Reconcile all overlapping sources, including known ex-dates and conflicts.
            self.tape.rights[code] = self.tape.load(code)[1]
            events = self._verified(code, day)
        if events is None:
            self.unresolved.add(key)
            return None
        history = self.tape.full_history(code)
        self.confirmed[key] = (history.evidence(day, day) if history else None) or {"source": "ARCHIVE"}
        return events


class DailyTape(ArchivedTape):
    def __init__(self, root, days, required, *, local_only=False, action_review=None):
        super().__init__(root, days[0], days[-1])
        self.action_review = action_review
        self.previous = dict(zip(days[1:], days))
        wanted = {day: set() for series in required.values() for day in series}
        for code, series in required.items():
            for day in series:
                wanted[day].add(code)
                prior = self.previous.get(day)
                if prior:
                    wanted.setdefault(prior, set()).add(code)
            _, self.rights[code] = self.load(code, include_prices=False)
        self.sessions = {}
        # Separate bounded cache so minute-audit downloads cannot evict the replay window.
        def load_day(item):
            day, codes = item
            source = daily_packages(root)
            try:
                if local_only:
                    rows = source.read_cached(date.fromisoformat(day))
                else:
                    try:
                        rows = source.fetch(date.fromisoformat(day))
                    except ProviderError as exc:
                        if not exc.retryable:
                            raise
                        rows = source.fetch(date.fromisoformat(day))
            except (OSError, ProviderError) as exc:
                return day, {}, getattr(exc, "error_type", type(exc).__name__)
            return day, {r.symbol.code: r for r in rows if r.symbol.code in codes and
                         r.symbol.market.value in ("SH", "SZ")}, None

        with ThreadPoolExecutor(max_workers=2) as pool:
            for day, rows, error in pool.map(load_day, sorted(wanted.items())):
                self.sessions[day] = rows
                if error:
                    self.errors[day] = error

    def actions(self, code, day):
        known = super().actions(code, day)
        if known is None and self.action_review is not None:
            return self.action_review(code, day)
        if known and isinstance(self.action_review, ResearchActions) and self.action_review.missing_payment(known):
            return self.action_review.complete_payment(code, day, known)
        return known

    def closes(self, day, codes):
        rows = self.sessions.get(day, {})
        return {code: rows[code] for code in codes & rows.keys()
                if rows[code].volume > 0 and isfinite(rows[code].close) and rows[code].close > 0}

    def openings(self, day, codes):
        rows = self.sessions.get(day, {})
        previous = self.sessions.get(self.previous.get(day), {})
        return {code: SimpleNamespace(open=rows[code].open, reference=rows[code].previous_close,
                                      name=rows[code].name, prior_volume=previous[code].volume if code in previous else None)
                for code in codes & rows.keys() if isfinite(rows[code].open) and rows[code].open > 0}


def match_open(book, bars, end, published, _capital):
    day = end.replace(hour=9, minute=30)
    events = []
    for order in sorted(book["pending"], key=lambda o: o["side"] != "SELL"):
        code = order["code"]
        row = bars.get(code)
        reason = rejection(order, row, day)
        if reason:
            events.append(dict(order, action="未成交", reason=reason))
        else:
            price = round(row.open * (1 + SLIPPAGE if order["side"] == "BUY" else 1 - SLIPPAGE), 4)
            events.append(execute_priced(book, order, row.open, price, day, int(row.prior_volume * PARTICIPATION),
                                         capacity_reason="前一交易日成交量的 1% 不足一个交易单位"))
    book["pending"] = []
    # Give new positions a valid mark even if the later close is missing.
    for code in bars.keys() & book["positions"].keys():
        book["positions"][code].update(price=bars[code].open, pricedAt=day.isoformat())
    return dict(at=day.isoformat(), events=events)


def rejection(order, row, day):
    if order["available"] != day.isoformat():
        return "委托未在该交易日开盘生效"
    if row is None:
        return "缺少未复权日线开盘"
    if not row.prior_volume:
        return "没有前一交易日的有效成交量"
    if not isfinite(row.reference) or row.reference <= 0:
        return "缺少官方开盘价格参考"
    # Approximate adverse limit-risk only from opening print and reference.
    # It intentionally uses no current-session high, low, closing price or volume.
    code = order["code"]
    width = .20 if code.startswith(("30", "688", "689")) else (.05 if "ST" in row.name.upper() else .10)
    upper, lower = money(row.reference * (1 + width)), money(row.reference * (1 - width))
    if (order["side"] == "BUY" and row.open >= upper) or (order["side"] == "SELL" and row.open <= lower):
        return "开盘触及不利方向的估算涨跌停"
    return None


def match_targets(book, weights, bars, end, retry):
    return cross_targets.trade(book, weights, bars, end.replace(hour=9, minute=30),
                               quote=lambda bar: bar.open,
                               capacity=lambda bar: (int(bar.prior_volume * PARTICIPATION),
                                                     "前一交易日成交量的 1% 不足一个交易单位"),
                               reject=rejection, retry=retry)


def evaluate(root, panel, phases, capital, *, target_aware=False, attribution=None):
    required = {}
    for sample in phases.values():
        for code, dates in needs(sample).items():
            required.setdefault(code, set()).update(dates)
    days = sorted({d for sample in phases.values() for d, *_ in sample["curve"]})
    tape = DailyTape(root, days, required)
    matcher = {"target_match": match_targets} if target_aware else {"opening_match": match_open}
    return {"method": "TDX_DAILY_OPEN_TARGET_V2" if target_aware else METHOD,
            "participation": PARTICIPATION, "unavailableDates": tape.errors, **{
        phase: replay(panel, sample, tape, capital, attribution=(attribution or {}).get(phase), **matcher)
        for phase, sample in phases.items()
    }}
