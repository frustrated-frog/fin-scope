"""Forecast the remaining 25 minutes from a completed raw opening bar."""
from collections import Counter
from datetime import date, datetime, timedelta
from math import copysign, expm1, log1p

import numpy as np
from sklearn.linear_model import LogisticRegression, Ridge

from finscope_market_data.forecast.trading_calendar import next_session
from finscope_market_data.overnight import continuation
from finscope_market_data.overnight.models import MinuteBar
from finscope_market_data.overnight.return_distribution import describe, digest
from finscope_market_data.overnight.tail_selection import MIN_PEERS, TARGET

VERSION = 'overnight-opening-update-v1'
BLEND_VERSION = 'opening-move-blend-v1'
BLEND = 'moveBlendProbability'
START = '09:35'
DEADLINE = '09:40'
TRAIN_DAYS = 60
CALIBRATION_DAYS = 20


def usable(bar, day, stamp):
    return (bar is not None and bar.ended_at == datetime.fromisoformat(f'{day}T{stamp}')
            and bar.amount > 0 and bar.high > bar.low)


def features(bar):
    # All measurements are within one bar. No previous close, ex-date price gap or future turnover.
    move = bar.close / bar.open - 1
    width = (bar.high - bar.low) / bar.open
    position = (bar.close - bar.low) / (bar.high - bar.low) - .5
    amount = log1p(bar.amount)
    return [move, abs(move), width, position, amount, move * width, position * width,
            move * (amount - 17), max(move, 0.) * position]


def bars(db, code, start, end):
    """A partial live day must not be completed with bars from a different source."""
    records = db.execute("""SELECT ended_at,payload FROM overnight_effective_minute
        WHERE code=? AND ended_at>=? AND ended_at<? AND substr(ended_at,12,5) IN (?,?)
        ORDER BY ended_at""", (code, start, end, START, TARGET))
    for stamp, raw in records:
        day, at = stamp[:10], stamp[11:16]
        bar = MinuteBar.model_validate_json(raw)
        if stamp == bar.ended_at.isoformat() and usable(bar, day, at):
            yield day, at, bar


def archived_open(db, code, day):
    first = next(bars(db, code, day, day + 'T09:35:01'), None)
    return first[2] if first else None


def history_start(day):
    return str(date.fromisoformat(day) - timedelta(days=180))


def history(db, codes, day, *, start=None):
    # Training and evaluation labels are same-day, unadjusted close / close returns.
    start = start or history_start(day)
    for code in sorted(codes):
        first = {}
        for session, at, bar in bars(db, code, start, day):
            if at == START:
                first[session] = bar
            elif session in first and str(next_session(date.fromisoformat(session) - timedelta(days=1))) == session:
                opening = first[session]
                yield session, code, features(opening), bar.close / opening.close - 1


def sample_before(samples, day):
    """The point and event forecasts must see exactly the same dated observations."""
    samples = sorted(r for r in samples if r[0] < day)
    if len({r[:2] for r in samples}) != len(samples):
        raise ValueError('Duplicate opening sample')
    counts = Counter(r[0] for r in samples)
    dates = sorted(d for d, n in counts.items() if n >= MIN_PEERS)
    sample = [r for r in samples if counts[r[0]] >= MIN_PEERS]
    return sample, dates


def fit(samples, day):
    sample, dates = sample_before(samples, day)
    if len(dates) < TRAIN_DAYS + CALIBRATION_DAYS:
        return None
    days, _, x, y = map(np.asarray, zip(*sample))
    split = dates[-CALIBRATION_DAYS]
    train = days < split
    up = y > 0
    if len(np.unique(up[train])) != 2:
        return None
    weights = continuation.weights(days[train])
    center = np.average(x[train], axis=0, weights=weights)
    spread = np.sqrt(np.average((x[train] - center) ** 2, axis=0, weights=weights))
    model = {'start': dates[0], 'trainingThrough': dates[-CALIBRATION_DAYS - 1], 'calibrationStart': split,
             'through': dates[-1], 'days': len(dates), 'samples': len(sample), 'trainingId': digest(sample),
             'center': center.tolist(), 'spread': np.maximum(spread, 1.e-8).tolist()}
    z = continuation.scale(x, model)
    # One unit per day. Outliers are bounded only when estimating coefficients.
    direction = LogisticRegression(C=.12, max_iter=200).fit(z[train], up[train], sample_weight=weights)
    size = Ridge(alpha=12.).fit(z[train], np.clip(y[train], -.05, .05), sample_weight=weights)
    w = continuation.weights(days[~train])

    def adjust(guess, actual, prior):
        # Estimate the level separately: a shift in the pool's up rate should not by
        # itself flip the cross-sectional signal. Shrink level to zero and slope to 1/2.
        center = np.average(guess, weights=w)
        residual = guess - center
        mass = w.sum() * prior ** 2
        gain = ((w * residual) @ actual + .5 * mass) / (w @ (residual ** 2) + mass)
        scale = float(np.clip(gain, 0., 1.))
        offset = np.average(actual, weights=w) / 3 - scale * center
        return [scale, float(offset)]

    volatility = Ridge(alpha=12.).fit(z[train], np.minimum(abs(y[train]), .05), sample_weight=weights)
    relative = y[~train] / np.maximum(volatility.predict(z[~train]), .001)
    tails = describe(relative, w / w.sum())
    model.update(moveBlendVersion=BLEND_VERSION, direction=direction.coef_[0].tolist(), bias=float(direction.intercept_[0]),
                 size=size.coef_.tolist(), intercept=float(size.intercept_),
                 volatility=volatility.coef_.tolist(), level=float(volatility.intercept_),
                 tails=[tails['p10'], tails['p90']],
                 probabilityFit=adjust(direction.predict_proba(z[~train])[:, 1] - .5, up[~train] - .5, .05),
                 returnFit=adjust(size.predict(z[~train]), np.clip(y[~train], -.05, .05), .003))
    return model


def blend_probability(base, expected, absolute_move):
    """Equal weights for direction and a Laplace approximation to the calibrated move."""
    # In a centered Laplace distribution the scale equals the mean absolute deviation.
    # Use the existing absolute-move forecast as its proxy, with the same floor as the interval.
    ratio = expected / max(.001, absolute_move)
    implied = .5 - .5 * copysign(1., ratio) * expm1(-abs(ratio))
    return (base + implied) / 2


def predict(model, bar):
    z = continuation.scale(np.asarray(features(bar)), model)
    logit = float(z @ model['direction'] + model['bias'])
    scale, offset = model['probabilityFit']
    p = .5 + offset + scale * (.5 * np.tanh(logit / 2))
    scale, offset = model['returnFit']
    expected = float(z @ model['size'] + model['intercept']) * scale + offset
    size = max(.001, float(z @ model['volatility'] + model['level']))
    low, high = model['tails']
    result = {'probability': float(np.clip(p, 0., 1.)), 'expected': expected,
              'p10': low * size, 'p90': high * size}
    if model.get('moveBlendVersion') == BLEND_VERSION:
        result[BLEND] = blend_probability(result['probability'], expected, size)
    return result
