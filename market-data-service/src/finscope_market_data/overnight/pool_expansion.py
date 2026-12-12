"""Prior-session, point-in-time nominations. Only the nominated subset needs live quotes."""
from collections import defaultdict
from itertools import zip_longest
import logging
from math import prod
from statistics import fmean, pstdev

from finscope_market_data.discovery.daily_matrix import slices
from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight.daily_inputs import package_files, _package, _package_lock
from finscope_market_data.paper.classic_components import percentiles
from finscope_market_data.providers.base import ProviderError

logger = logging.getLogger(__name__)
POOL_VERSION = 'overnight-diverse-v2'
BATCH_SIZE = 80
LOOKBACK = 20


def package_universe(directories, decision):
    days = []
    day = decision.date()
    for _ in range(LOOKBACK):
        day = previous_session(day)
        if not day:
            return {}
        days.append(str(day))
    files = package_files(directories, days[-1], days[0], decision)
    if not set(days).issubset(files):
        return {}
    with _package_lock:
        batches = [_package(*files[day]) for day in days]
    members = {}
    for key in set.intersection(*(set(batch) for batch in batches)):
        code = key.split(':')[1]
        if not code.startswith(('600', '601', '603', '605', '000', '001', '002', '003', '300', '301')):
            continue
        points = [batch[key] for batch in batches]
        amounts = [p[2] for p in points]
        if fmean(amounts) < 100_000_000:
            continue
        ratios = [p[0] for p in points]
        if min(ratios) <= 0:
            continue
        members[code] = {'relative_momentum_20': prod(ratios) - 1, 'volatility_20': pstdev(ratios),
                         'momentum_5': prod(ratios[:5]) - 1, 'return_1': ratios[0] - 1,
                         'amount_ratio_20': amounts[0] / fmean(amounts),
                         'newHigh': min(prod(ratios[:i]) for i in range(1, LOOKBACK + 1)) > 1}
    return members


def lane_order(members, industries):
    momentum = percentiles({c: v['relative_momentum_20'] for c, v in members.items()})
    stability = percentiles({c: -v['volatility_20'] for c, v in members.items()})
    sectors = defaultdict(list)
    lanes = defaultdict(list)
    for code, values in members.items():
        lanes['STABLE_TREND'].append((momentum[code] + stability[code], code))
        week, last, amount = (values.get(k) for k in ('momentum_5', 'return_1', 'amount_ratio_20'))
        if week is None:
            continue
        if industries.get(code):
            sectors[industries[code]].append((week, code))
        if last is None or amount is None:
            continue
        if week < 0 and last > 0:
            lanes['REVERSAL'].append((-week, code))
        if values['relative_momentum_20'] > 0 and last < 0 and 0 < amount < 1:
            lanes['PULLBACK'].append((momentum[code] - amount, code))
        if values.get('newHigh') and amount > 1:
            lanes['BREAKOUT'].append((amount, code))
    for peers in sectors.values():
        strength = fmean(value for value, _ in peers)
        if len(peers) >= 3 and strength > 0:
            lanes['INDUSTRY'].append((strength, max(peers)[1]))
    return {lane: [c for _, c in sorted(lanes[lane], key=lambda item: (-item[0], item[1]))]
            for lane in ('STABLE_TREND', 'REVERSAL', 'PULLBACK', 'BREAKOUT', 'INDUSTRY')}


def interleave(lanes):
    seen = set()
    for group in zip_longest(*lanes.values()):
        for lane, code in zip(lanes, group):
            if code and code not in seen:
                seen.add(code)
                yield code, lane


def diversified_pool(directory, directories, decision):
    prior = previous_session(decision.date())
    if not prior:
        return {}
    try:
        sample = next(slices(directory, str(prior), str(prior), decision), None) if directory else None
    except (OSError, ValueError, KeyError, TypeError):
        logger.exception('Daily industry archive unavailable for %s', prior)
        sample = None
    rows = sample['rows'] if sample else []
    try:
        members = package_universe(directories, decision)
    except (OSError, ValueError, ProviderError):
        logger.exception('Incomplete TDX universe for %s', prior)
        members = {}
    source = 'TDX' if members else 'DISCOVERY'
    if not members:
        members = {r['code']: r['values'] for r in rows if r['code'].startswith(('60', '00', '30'))
                   and all(r['values'].get(k) is not None for k in ('relative_momentum_20', 'volatility_20'))}
    industries = {r['code']: r['industry'] for r in rows}
    pool = {}
    for code, lane in interleave(lane_order(members, industries)):
        pool[code] = {'poolDay': str(prior), 'momentum': members[code]['relative_momentum_20'],
                      'volatility': members[code]['volatility_20'], 'lane': lane, 'industry': industries.get(code),
                      'universeSize': len(members), 'universeSource': source}
        if len(pool) == BATCH_SIZE:
            break
    return pool
