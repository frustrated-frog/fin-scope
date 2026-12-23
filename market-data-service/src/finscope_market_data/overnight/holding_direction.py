"""Convert frozen holding return estimates to a separate next-close direction forecast."""
from datetime import date, datetime
from statistics import NormalDist, fmean, pstdev

from finscope_market_data.discovery.daily_matrix import number
from finscope_market_data.forecast.trading_calendar import next_session, previous_session
from finscope_market_data.overnight.direction_dataset import TARGET
from finscope_market_data.overnight.learning import VALIDATION_WINDOW
from finscope_market_data.overnight.return_distribution import digest

VERSION = 'holding-close-mean-v1'
KEY = 'holdingDirection'


def close_estimates(target, research, day, cutoff, generated):
    estimates = {}
    joint = target.get('joint') or {}
    value = number(joint.get('expectedNetReturn'))
    if (joint.get('status') == 'AVAILABLE' and value is not None and joint.get('artifactId')
            and joint['artifactId'] == research.get('artifactId')
            and research.get('trainedAt') and datetime.fromisoformat(research['trainedAt']) < cutoff):
        estimates['JOINT'] = value
    daily = target.get('factorForecast') or {}
    inputs = research.get('dailyInputs') or {}
    value = number(daily.get('expectedNetReturn'))
    if (daily.get('status') == 'RESEARCH' and value is not None and inputs.get('status') == 'AVAILABLE'
            and inputs.get('day') in (day.isoformat(), str(previous_session(day)))
            and inputs.get('asOf') and cutoff <= datetime.fromisoformat(inputs['asOf']) <= generated):
        estimates['DAILY_MINUTE'] = value
    return estimates


def historical_moves(target, day):
    # Validation actuals are net returns under this same cost profile. A constant fee
    # does not change their dispersion. Never include an exit at today's close.
    checks = target.get('validation') or []
    if len(checks) != VALIDATION_WINDOW:
        return None
    moves = {}
    for check in checks:
        signal = date.fromisoformat(check['signalDate'])
        exit_day = next_session(signal)
        actual = number(check.get('actual'))
        if not exit_day or exit_day >= day or signal.isoformat() in moves or actual is None:
            return None
        moves[signal.isoformat()] = actual
    return moves


def predict(report):
    direction = report.get('closeDirection') or {}
    research = report.get('jointResearch') or {}
    if (report.get('mode') != 'AFTER_CLOSE_HOLDING' or report.get('cutoff') != '15:00'
            or report.get('entryRule') != 'EXISTING_POSITION_CLOSE_REFERENCE'
            or report.get('evidenceKind') != 'FORWARD' or research.get('cohort') != 'AUTOMATIC'
            or direction.get('target') != TARGET or direction.get('selectedModel') in (None, 'PRIOR')
            or direction.get('assessmentStatus') == 'BASELINE_ONLY'):
        return None
    day = date.fromisoformat(report['signalDate'])
    cutoff = datetime.fromisoformat(f'{day}T15:00')
    generated = datetime.fromisoformat(report['generatedAt'])
    live = number(direction.get('upProbability'))
    cost = number(report.get('costBps'))
    price = number(report.get('referencePrice'))
    following = next_session(day)
    if (not following or report.get('targetDate') != str(following) or generated.date() != day or generated < cutoff
            or report.get('dataThrough') != cutoff.isoformat() or direction.get('referenceAt') != cutoff.isoformat()
            or price is None or price <= 0 or price != direction.get('referencePrice')
            or live is None or not 0 <= live <= 1 or cost is None or not 0 <= cost <= 200):
        return None
    base = {'version': VERSION, 'target': TARGET, 'referenceAt': cutoff.isoformat(), 'referencePrice': price,
            'incumbentProbability': live, 'costBps': cost}
    targets = [t for t in report.get('targets', []) if t.get('target') == 'CLOSE']
    if len(targets) != 1:
        return {**base, 'status': 'FALLBACK', 'reason': 'NO_UNIQUE_CLOSE', 'upProbability': live}
    target = targets[0]
    estimates = close_estimates(target, research, day, cutoff, generated)
    if not estimates:
        return {**base, 'status': 'FALLBACK', 'reason': 'NO_ESTIMATE', 'upProbability': live}
    moves = historical_moves(target, day)
    sigma = pstdev(moves.values()) if moves else 0.
    if sigma <= 1.e-8:
        return {**base, 'status': 'FALLBACK', 'reason': 'NO_SCALE', 'upProbability': live}
    # Both estimates are from today's close. Undo the fee once for the raw price target.
    expected = fmean(estimates.values()) + cost / 10000
    return {**base, 'status': 'SHADOW', 'netEstimates': estimates, 'expectedMove': expected,
            'volatility': sigma, 'samples': len(moves), 'historyId': digest(moves),
            'upProbability': NormalDist().cdf(expected / sigma)}
