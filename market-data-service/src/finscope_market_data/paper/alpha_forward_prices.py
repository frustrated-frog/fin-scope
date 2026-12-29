"""Complete prospective equity signals from dated exchange closes, without editing historical snapshots."""
from datetime import date
from types import SimpleNamespace

from ..providers.base import ProviderError
from ..providers.tdx_package import TdxDailyPackageService
from ..risk_factors import BENCHMARK
from .alpha_daily import get, save

FIELDS = ("open", "high", "low", "close", "volume", "amount")
INDEX_SYMBOL = tuple(BENCHMARK.split(":"))


def compatible_bars(previous, current, prior_signal, observed, min_checks=100):
    """The latest raw bar is on the same basis only when both previous closes agree with prior QFQ."""
    eligible = {}
    for code, bar in current.items():
        old = previous.get(code)
        prior = prior_signal.get(code)
        if not old or not prior or not bar.volume or not bar.amount or min(bar.open, bar.low, bar.close) <= 0:
            continue
        if abs(bar.previous_close - old.close) >= 0.0001 or abs(prior.close - old.close) >= 0.0001:
            continue
        eligible[code] = bar
    overlap = eligible.keys() & observed.keys()
    def agrees(a, b):
        return (all(abs(getattr(a, key) - getattr(b, key)) <= 0.005 for key in FIELDS[:4])
                and abs(a.volume / b.volume - 1) < 0.02 and abs(a.amount / b.amount - 1) < 0.02)
    matches = sum(agrees(eligible[c], observed[c]) for c in overlap)
    if len(overlap) < min_checks or matches < 0.99 * len(overlap):
        raise ValueError("盘后包和独立前复权行情的同日核对未通过")
    return {c: [getattr(b, k) for k in FIELDS] for c, b in eligible.items() if c not in observed}, len(overlap), matches


def equity_closes(root, day):
    return equity_session(root, day, with_index=False)[0]


def equity_session(root, day, *, with_index=True):
    """Read one dated package. Keep the Shanghai index out of the six-digit equity map."""
    provider = TdxDailyPackageService(root / "alpha-equity-packages", a_shares_only=True,
                                      extra_symbols=(INDEX_SYMBOL,) if with_index else ())
    equities, index = {}, None
    for record in provider.fetch(date.fromisoformat(day)):
        if record.volume <= 0 or record.amount <= 0:
            continue
        market, code = record.symbol.market.value, record.symbol.code
        if (market, code) == INDEX_SYMBOL:
            index = round(record.close, 2)
        elif market in ("SH", "SZ"):
            equities[code] = record
    return equities, index


def extend_panel(root, panel, end):
    """Used only before forward signals. Native QFQ always wins. Never supply a future trading bar."""
    if panel.days[-1] != end:
        raise ValueError("缺少信号日的指数收盘")
    cache = root / "alpha-forward-closes"
    cache.mkdir(exist_ok=True)
    for d in panel.days[-22:-1]:
        entry = get(cache / (d + ".json"))
        if entry:
            merge(panel.prices[d], entry["bars"])
    prev = panel.days[-2]
    path = cache / (end + ".json")
    entry = get(path)
    if not entry and len(panel.prices[end]) < .90 * len(panel.prices[prev]):
        try:
            prior = equity_closes(root, prev)
            today = equity_closes(root, end)
            bars, overlap, matches = compatible_bars(prior, today, panel.prices[prev], panel.prices[end])
        except (ProviderError, OSError, ValueError):
            # Do not block an already sufficient native panel. Each caller enforces its own 80% gate.
            return dict(source="仅独立前复权行情，补充源未通过核对", checked=0, matched=0)
        entry = dict(day=end, previous=prev, source="TDX_OFFICIAL_DAILY_PACKAGE", overlap=overlap,
                     matches=matches, bars=bars)
        save(path, entry)
    if entry:
        merge(panel.prices[end], entry["bars"])
    return dict(source="独立前复权行情及已核对的 A 股盘后包" if entry else "独立前复权行情",
                checked=entry["overlap"] if entry else 0, matched=entry["matches"] if entry else 0)


def merge(prices, rows):
    for c, values in rows.items():
        if c not in prices:
            prices[c] = SimpleNamespace(**dict(zip(FIELDS, values)))


class ForwardTape:
    """Use a dated, validated raw equity close for buying power and marking. Never substitute an adjusted quote."""
    def __init__(self, root, fallback):
        self.root = root
        self.fallback = fallback
        self.days = {}
        self.errors = fallback.errors

    def close(self, code, day):
        if day not in self.days:
            try:
                self.days[day] = equity_closes(self.root, day)
            except (ProviderError, OSError):
                self.days[day] = {}
        bar = self.days[day].get(code)
        return bar.close if bar else self.fallback.close(code, day)
