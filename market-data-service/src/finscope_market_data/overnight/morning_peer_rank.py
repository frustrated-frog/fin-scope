"""Test a within-session ordering. Tree outputs are relative scores, never probabilities."""
import lightgbm as lgb
import numpy as np

from finscope_market_data.discovery.daily_matrix import number
from finscope_market_data.overnight import continuation, morning_intraday_rank, morning_peer_features
from finscope_market_data.overnight.morning_scan_replay import LOOKBACK

VERSION = 'overnight-morning-peer-rank-v1'
ROUNDS = 60


def training(features, prices, as_of):
    """Assign one unit of weight per date and remove the common up rate from each training label."""
    if (features.ndim != 3 or prices.shape != features.shape[:2] or not 1 < as_of <= len(prices)
            or features.shape[-1] != len(morning_peer_features.COLUMNS)):
        raise ValueError('Invalid morning stock training range')
    # Signal t settles at t+1. The last usable signal is as_of - 2.
    first, stop = max(0, as_of - LOOKBACK), as_of - 1
    available = np.isfinite(prices[first:stop]) & np.isfinite(features[first:stop, :, 0])
    counts = available.sum(axis=1)
    days = counts >= continuation.MIN_PEERS
    if days.sum() < continuation.TRAIN_DAYS:
        raise ValueError('Insufficient dates for morning stock ranking')
    i, j = np.where(available & days[:, None])
    signals = i + first
    up = (prices[signals, j] > 0).astype(float)
    weights = 1. / counts[i]
    rate = np.bincount(i, weights=weights * up)[i]
    return features[signals, j], up - rate, weights, signals


def fit(features, prices, as_of, dates):
    x, residuals, weights, signals = training(features, prices, as_of)
    if len(dates) != len(prices) + 1 or dates[signals[-1] + 1] >= dates[as_of]:
        raise ValueError('Overlapping morning stock labels and predictions')
    config = dict(objective='regression', learning_rate=.045, num_leaves=6, max_depth=3,
                  min_data_in_leaf=max(150, len(x) // 100), lambda_l2=2, max_bin=31,
                  force_col_wise=True, deterministic=True, num_threads=1, seed=2026, verbosity=-1)
    model = lgb.train(config, lgb.Dataset(x, label=residuals, weight=weights), num_boost_round=ROUNDS)
    audit = dict(asOf=str(dates[as_of]), firstSignal=str(dates[signals[0]]),
                 lastOutcome=str(dates[signals[-1] + 1]), trainingDays=int(np.unique(signals).size),
                 samples=len(x), minLeaf=config['min_data_in_leaf'])
    return model, audit


def redistribute(probabilities, scores):
    """Protect extreme ranks, including ties. Reassign the same scores only across a mixed middle."""
    if (probabilities.keys() != scores.keys() or any(number(v) is None for v in scores.values())
            or any(number(p) is None or not 0 <= p <= 1 for p in probabilities.values())):
        raise ValueError('Expected complete morning stock scores and probabilities')
    result = probabilities.copy()
    edge = morning_intraday_rank.PROTECTED
    ordered = sorted(probabilities.values())
    if len(ordered) < 2 * edge + 2:
        return result
    middle = [c for c, p in probabilities.items() if ordered[edge - 1] < p < ordered[-edge]]
    slots = sorted(probabilities[c] for c in middle)
    if not slots or not slots[0] <= .5 < slots[-1]:
        return result

    def priority(code):
        return scores[code], probabilities[code]

    sequence = sorted(middle, key=priority)
    for i, code in enumerate(sequence):
        if i and priority(sequence[i - 1]) == priority(code) and slots[i - 1] != slots[i]:
            return probabilities.copy()
        result[code] = slots[i]
    return result
