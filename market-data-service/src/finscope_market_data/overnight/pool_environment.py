"""Market breadth, leave-one-out peers and the prior trading day's published industry flow."""
from datetime import date
import logging
from statistics import fmean

from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight import environment, industry_flow, pool_signals
from finscope_market_data.overnight.industry_peers import active_industries, industry_stats

logger = logging.getLogger(__name__)


def describe(window, rows, tape, prior):
    snapshot, quotes = tape
    active = active_industries(snapshot)
    mean = fmean(q['return'] for q in quotes.values())
    breadth = fmean(q['return'] > 0 for q in quotes.values())
    amounts = prior['netInflow'] if prior else {}
    observed = [abs(v) for name, v in amounts.items() if name in active]
    # Do not rank a few surviving sectors as though they represented the entire market.
    usable = len(observed) >= max(20, .75 * len(active))
    peers = {}
    for code in rows:
        sector = industry_stats(code, active, quotes)
        if not sector:
            continue
        peers[code] = sector
        names = sector['industries']
        if usable and len(names) == 1 and names[0] in amounts:
            amount = amounts[names[0]]
            magnitude = sum(x <= abs(amount) for x in observed) / len(observed)
            sector['netInflow'] = amount
            sector['flowScore'] = magnitude if amount > 0 else -magnitude if amount < 0 else 0.
    return {'mean': mean, 'breadth': breadth, 'regime': environment.regime_for(breadth),
            'quotes': len(quotes), 'marketAt': snapshot['receivedAt'], 'peers': peers,
            'previous': str(previous_session(date.fromisoformat(window['day']))) if prior else None,
            'flowAt': prior['calculatedAt'] if prior else None,
            'flowReceivedAt': prior['receivedAt'] if prior else None, 'industries': len(observed)}


def inputs(db, windows, through):
    contexts = {}
    available = db.execute("SELECT 1 FROM sqlite_master WHERE name='overnight_automation_meta'").fetchone()

    def collect(window, rows, tape):
        key = window['day'], window['cutoff']
        # Import time is an additional constraint on real forecasts. Never revise an old forward input.
        limit = min(through, pool_signals.input_time(window)) if window['origin'] == 'FORWARD' else through
        try:
            prior = industry_flow.prior(db, window['day'], limit) if available else None
            contexts[key] = describe(window, rows, tape, prior)
        except (KeyError, ValueError, TypeError, AttributeError):
            logger.exception('Ignoring invalid risk context on %s %s', *key)

    return pool_signals.inputs(db, windows, on_sample=collect), contexts


def bounded(value):
    return max(-2., min(2., value))


def readings(context, code, heat):
    """Fixed scales. Vary the sensitivity to a high scan return with broad and peer participation."""
    if not context:
        return {}
    breadth = bounded((context['breadth'] - .5) / .3)
    pressure = bounded(heat)
    result = {'market': [breadth, bounded(context['mean'] / .02), breadth * pressure]}
    sector = context['peers'].get(code)
    if sector:
        relative = bounded((sector['mean'] - context['mean']) / .02)
        participation = bounded((sector['breadth'] - context['breadth']) / .3)
        result['industry'] = [relative, participation, participation * pressure]
        if 'flowScore' in sector:
            score = sector['flowScore']
            result['flow'] = [score, score * relative]
    return result
