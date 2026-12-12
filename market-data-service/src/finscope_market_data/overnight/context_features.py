"""Lagged, leave-one-out research-pool context. This is not full-market breadth."""
from datetime import datetime, timedelta
import hashlib
import json

import numpy as np

from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight.industry_peers import active_industries, sector_members
from finscope_market_data.overnight.engine import expected_times, features, group_bars
from finscope_market_data.overnight.direction_dataset import build_direction_panel
from finscope_market_data.overnight.multiscale_features import multiscale_features

INDEX_CODES = ('000300.SH', '000852.SH', '399006.SZ')
FEATURES = ('POOL_RETURN', 'POOL_UP_SHARE', 'POOL_DISPERSION', 'POOL_INTRADAY', 'POOL_LAST_30M',
            'RELATIVE_POOL_RETURN', 'RELATIVE_POOL_LAST_30M', 'POOL_DOWN_3_SHARE',
            'INDUSTRY_PEER_RETURN', 'INDUSTRY_PEER_UP_SHARE', 'RELATIVE_INDUSTRY_RETURN', 'INDUSTRY_AVAILABLE',
            'CSI300_RETURN', 'CSI300_AVAILABLE', 'CSI1000_RETURN', 'CSI1000_AVAILABLE', 'GEM_INDEX_RETURN', 'GEM_INDEX_AVAILABLE')
MIN_PEERS = 19


def context_time(day, cutoff):
    return datetime.fromisoformat(f'{day}T{cutoff}:00') - timedelta(minutes=10)


def stock_context(grouped, day, cutoff):
    stamp = context_time(day, cutoff)
    times = expected_times(stamp.strftime('%H:%M'))
    bars = grouped.get(day, {})
    prior = grouped.get(previous_session(day), {}).get('15:00')
    if prior is None or prior.amount <= 0 or any(t not in bars or bars[t].amount <= 0 for t in times):
        return None
    last = bars[times[-1]].close
    return {'return': last / prior.close - 1, 'intraday': last / bars[times[0]].open - 1,
            'last30': last / bars[times[-7]].close - 1, 'observedAt': stamp.isoformat()}


def context_features(code, own, snapshot, memberships=(), *, industries=None):
    pool = snapshot['pool']
    peers = sorted(set(pool) - {code})
    if (own is None or len(peers) < MIN_PEERS
            or len(pool) / max(snapshot['expectedSymbols'], 1) < .75):
        return None
    returns = np.array([pool[peer]['return'] for peer in peers])
    short = float(np.mean([pool[peer]['last30'] for peer in peers]))
    mean = float(returns.mean())
    values = [mean, float(np.mean(returns > 0)), float(returns.std()),
              float(np.mean([pool[peer]['intraday'] for peer in peers])), short,
              own['return'] - mean, own['last30'] - short, float(np.mean(returns <= -.03))]
    active = active_industries(snapshot, memberships) if industries is None else industries
    _, industry = sector_members(code, active)
    industry = sorted(industry.intersection(peers))
    if len(industry) >= 2:
        sector = [pool[peer]['return'] for peer in industry]
        values.extend([float(np.mean(sector)), float(np.mean(np.array(sector) > 0)), own['return'] - float(np.mean(sector)), 1.])
    else:
        values.extend([0.] * 4)
    for index in INDEX_CODES:
        record = snapshot.get('indices', {}).get(index)
        values.extend([record['return'], 1.] if record else [0., 0.])
    return values


def build_context_panel(store, members, cutoff, through, *, contexts=None, memberships=(), include_multiscale=False):
    base, audit = build_direction_panel(store, members, cutoff, through)
    days = sorted({row['signalDate'] for row in base})
    pool_by_day = {day: {} for day in days}
    history_by_key = {}
    # Keep compact per-stock/day observations, not 120 full minute histories
    # resident at once. A long-lived sample library must remain bounded in RAM.
    for code in sorted(set(members)):
        grouped = group_bars(store.bars(code, through))
        complete = {day for day, bars in grouped.items() if features(bars, '15:00') is not None} if include_multiscale else set()
        for day in days:
            signal_day = datetime.fromisoformat(day).date()
            value = stock_context(grouped, signal_day, cutoff)
            if value is not None:
                pool_by_day[day][code] = value
            if include_multiscale:
                history_by_key[(day, code)] = multiscale_features(grouped, signal_day, cutoff, complete_dates=complete)
    snapshots, sectors = {}, {}
    historical_reconstruction = 0
    for day in days:
        decision = datetime.fromisoformat(f'{day}T{cutoff}:00')
        snapshot = contexts.at(day, cutoff, decision) if contexts else None
        if snapshot is None:
            snapshot = {'signalDate': day, 'pool': pool_by_day[day], 'expectedSymbols': len(members), 'indices': {}}
            historical_reconstruction += 1
        snapshots[day] = snapshot
        sectors[day] = active_industries(snapshot, memberships)
    rows, missing_history, missing_context = [], 0, 0
    for row in base:
        code, day = row['instrumentCode'], row['signalDate']
        own = pool_by_day[day].get(code)
        x = context_features(code, own, snapshots[day], industries=sectors[day])
        history = history_by_key.get((day, code)) if include_multiscale else []
        if x is None:
            missing_context += 1
            continue
        if history is None:
            missing_history += 1
            continue
        rows.append({**row, 'features': row['features'] + x + history})
    # Context flags precede optional history features; never rely on tail offsets.
    context_offset = len(base[0]['features']) if base else 0
    audit.update(fingerprint=hashlib.sha256(json.dumps(rows, sort_keys=True, allow_nan=False).encode()).hexdigest(),
                 rows=len(rows), dayCount=len({r['signalDate'] for r in rows}),
                 symbolCount=len({r['instrumentCode'] for r in rows}), missingContextRows=missing_context,
                 missingHistoryRows=missing_history, historyWindows=[5, 10, 20] if include_multiscale else [],
                 reconstructedDays=historical_reconstruction, contextLagMinutes=10,
                 industryRows=sum(row['features'][context_offset + 11] == 1 for row in rows),
                 indexRows=sum(any(row['features'][context_offset + i] == 1 for i in (13, 15, 17)) for row in rows),
                 contextScope='固定研究股票池，非全市场；行业成员只在记录可用日期后生效')
    return rows, audit
