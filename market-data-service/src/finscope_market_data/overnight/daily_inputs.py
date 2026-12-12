"""Point-in-time technical inputs for any individual overnight security."""
from datetime import date, timedelta
from functools import lru_cache
from threading import Lock

import numpy as np

from finscope_market_data.discovery.daily_matrix import local
from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.providers.tdx_package import TdxDailyPackageService
from finscope_market_data.research_features import HistoricalFeatures

FIELDS = ('relative_momentum_20', 'volatility_20', 'amount_ratio_20')
PACKAGE_BASIS = 'TDX_RETURN_CHAIN'
_package_lock = Lock()


@lru_cache(maxsize=90)
def _package(path, revision):
    day = date.fromisoformat(path.stem)
    records = TdxDailyPackageService.parse(path.read_bytes(), day, a_shares_only=True)
    return {r.symbol.cache_key: (r.close / r.previous_close, r.volume, r.amount)
            for r in records if r.previous_close > 0 and r.volume > 0}


def package_files(directories, first, last, as_of):
    files = {}
    for directory in directories:
        for path in directory.glob('????????.zip'):
            day = date.fromisoformat(path.stem).isoformat()
            if first <= day <= last:
                stamp = path.stat().st_mtime_ns
                if stamp / 1e9 <= local(as_of).timestamp() and (day not in files or stamp < files[day][1]):
                    files[day] = (path, stamp)
    return files


class OvernightDailyInputs:
    def __init__(self, store, directories):
        self.store = store
        self.directories = directories

    def package_prices(self, key, first, last, as_of):
        files = package_files(self.directories, first, last, as_of)
        prices = {}
        level = 1.
        for day, item in sorted(files.items()):
            with _package_lock:
                point = _package(*item).get(key)
            if point:
                change, volume, amount = point
                level *= change
                prices[day] = (None, level, PACKAGE_BASIS, volume, amount)
        return prices

    def load(self, request, as_of):
        code, market = request.instrument_code.split('.')
        key = f'{market}:{code}'
        prior = previous_session(request.signal_date)
        today = str(request.signal_date)
        dates = [today, str(prior)] if request.mode == 'AFTER_CLOSE_HOLDING' else [str(prior)]
        first = str(request.signal_date - timedelta(days=250))
        snapshots = self.store.research_prices({key}, first, dates[0], as_of=as_of).get(key, {})
        sources = [('QFQ', snapshots)]
        # Prefer the freshest eligible day, even if today's bars only exist in the package.
        for wanted in dates:
            for basis, prices in sources:
                result = make_frame(key, wanted, basis, prices)
                if result:
                    return result
            if len(sources) == 1:
                packages = self.package_prices(key, first, dates[0], as_of)
                sources.append((PACKAGE_BASIS, packages))
                result = make_frame(key, wanted, PACKAGE_BASIS, packages)
                if result:
                    return result
        return {'day': None, 'status': 'MISSING_DAILY_INPUT', 'expectedDay': dates[0]}, None


def make_frame(key, day, basis, prices):
    if not prices.get(day):
        return None
    feature = HistoricalFeatures([key], sorted(prices), {key: prices}, None, price_basis=basis)

    @lru_cache(maxsize=None)
    def vector(day_key):
        if day_key not in feature.dates:
            return None
        values = feature.technical(day_key, [key]).iloc[0][list(FIELDS)].to_numpy(dtype=float)
        return values if np.isfinite(values).all() else None

    current = vector(day)
    if current is None:
        return None
    return {'status': 'AVAILABLE', 'day': day, 'source': basis,
            'values': dict(zip(FIELDS, current.tolist()))}, vector
