"""Previous session open-to-close returns for the joint model's fixed research universe."""
from datetime import datetime
from functools import lru_cache
import hashlib
import json
import logging
import math

from finscope_market_data.discovery.daily_matrix import ZONE
from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight.daily_inputs import package_files
from finscope_market_data.overnight.joint_dataset import MIN_SYMBOLS, contexts
from finscope_market_data.overnight.universe import POOL_KEY
from finscope_market_data.providers.base import ProviderError
from finscope_market_data.providers.tdx_package import TdxDailyPackageService

logger = logging.getLogger(__name__)
SOURCE = 'TDX_PRIOR_SESSION_V1'


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


@lru_cache(maxsize=8)
def package_context(path, revision, day, codes):
    """A package replacement invalidates the cached aggregate. Do not retain the full market."""
    before = path.stat()
    if (path.is_symlink() or before.st_mtime_ns != revision
            or before.st_size > TdxDailyPackageService.max_download_bytes):
        return None
    content = path.read_bytes()
    if path.stat().st_mtime_ns != revision:
        return None
    rows = TdxDailyPackageService.parse(content, day, a_shares_only=True)
    values = {r.symbol.code + '.' + r.symbol.market.value: r.close / r.open - 1 for r in rows
              if min(r.open, r.close, r.amount, r.volume) > 0}
    observed = [values[c] for c in codes if c in values]
    context = contexts({str(day): observed}).get(str(day))
    if not context:
        return None
    return {**context, 'date': str(day), 'source': SOURCE, 'packageDigest': hashlib.sha256(content).hexdigest(),
            'availableAt': datetime.fromtimestamp(revision / 1e9, ZONE).replace(tzinfo=None).isoformat()}


def fallback(meta, directories, decision, universe):
    """Only used if the artifact itself lacks the exact preceding exchange session."""
    day = previous_session(decision.date())
    if not day or not directories or not universe:
        return None
    try:
        pool = meta.get(POOL_KEY) or {}
        members = pool.get('members', [])
        codes = tuple(sorted(row['instrumentCode'] for row in members))
        if (pool.get('fingerprint') != universe or len(set(codes)) != len(codes)
                or hashlib.sha256('|'.join(codes).encode()).hexdigest() != universe
                or any(not row.get('joinedAt') or row['joinedAt'] >= decision.isoformat() for row in members)):
            return None
        source = package_files(directories, str(day), str(day), decision).get(str(day))
        if not source:
            return None
        stamp = datetime.fromtimestamp(source[1] / 1e9, ZONE).replace(tzinfo=None)
        if not f'{day}T15:00:00' <= stamp.isoformat() < decision.isoformat():
            return None
        context = package_context(*source, day, codes)
        if not context:
            return None
        result = {**context, 'universe': universe, 'members': len(codes)}
        return {**result, 'fingerprint': fingerprint(result)}
    except (OSError, ProviderError, ValueError, KeyError, TypeError):
        logger.exception('Cannot verify the previous research pool for %s', day)
        return None


def valid(snapshot, decision, universe):
    previous = previous_session(decision.date())
    if not previous or not isinstance(snapshot, dict) or not universe:
        return False
    try:
        return (snapshot['source'] == SOURCE and snapshot['date'] == str(previous) and snapshot['universe'] == universe
                and f'{previous}T15:00:00' <= snapshot['availableAt'] < decision.isoformat()
                and MIN_SYMBOLS <= snapshot['count'] <= snapshot['members']
                and len(snapshot['packageDigest']) == 64 and 0 <= snapshot['upShare'] <= 1
                and math.isfinite(snapshot['mean']) and math.isfinite(snapshot['dispersion'])
                and snapshot['dispersion'] >= 0
                and snapshot['fingerprint'] == fingerprint({k: v for k, v in snapshot.items() if k != 'fingerprint'}))
    except (KeyError, TypeError, ValueError):
        return False
