"""Same-clock net-return estimates, computed separately for every exit."""
from datetime import date
import numpy as np

from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight.daily_inputs import FIELDS

MIN_DAYS = 24


def estimate(x, y, current):
    scale = np.std(x, axis=0)
    standardized = (x - np.mean(x, axis=0)) / np.where(scale > 1e-8, scale, 1.)
    beta = np.linalg.solve(standardized.T @ standardized + 20 * np.eye(x.shape[1]),
                           standardized.T @ (y - y.mean()))
    effects = np.clip((current - x.mean(axis=0)) / np.where(scale > 1e-8, scale, 1.), -4, 4) * beta
    return float(y.mean() + effects.sum()), dict(zip(FIELDS, effects[-len(FIELDS):].tolist()))


def daily_forecasts(request, context, vector, samples, minute):
    if vector is None or minute is None:
        return {}
    same_day = context['day'] == str(request.signal_date)
    current = np.r_[minute, vector(context['day'])]
    result = {}
    for target, labels in samples.items():
        x, y = [], []
        for sample in labels:
            signal = date.fromisoformat(sample['signalDate'])
            daily = vector(str(signal if same_day else previous_session(signal)))
            if daily is not None:
                x.append(np.r_[sample['features'], daily])
                y.append(sample['actualNetReturn'])
        row = {'sampleCount': len(y), 'minimumDays': MIN_DAYS, 'status': 'INSUFFICIENT'}
        if len(y) >= MIN_DAYS:
            expected, effects = estimate(np.array(x), np.array(y), current)
            row.update(status='RESEARCH', expectedNetReturn=expected, contributions=effects)
        result[target] = row
    return result


def projections(report):
    results = {}
    for target in report.get('targets', []):
        choices = {}
        joint = target.get('joint') or {}
        daily = target.get('factorForecast') or {}
        if daily.get('status') == 'RESEARCH':
            choices['DAILY_MINUTE'] = daily['expectedNetReturn']
        if joint.get('status') == 'AVAILABLE' and joint.get('expectedNetReturn') is not None:
            choices['JOINT'] = joint['expectedNetReturn']
        if target.get('probabilitySource') == 'CALIBRATED_MODEL' and target.get('expectedNetReturn') is not None:
            choices['LOCAL'] = target['expectedNetReturn']
        results[target['target']] = choices
    return results
