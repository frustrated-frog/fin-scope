from datetime import date, datetime
from types import SimpleNamespace

import numpy as np
from finscope_market_data.forecast.trading_calendar import next_session
from finscope_market_data.overnight.daily_inputs import OvernightDailyInputs
from finscope_market_data.overnight.horizon_forecasts import daily_forecasts


def test_tail_does_not_see_unfinished_daily_bar_and_holding_uses_published_bar():
    prices = {}
    d = date(2026, 8, 3)
    for i in range(42):
        prices[str(d)] = (1, i + 10, 'QFQ', 1000, 10000 + i)
        last = d
        d = next_session(d)
    store = SimpleNamespace(research_prices=lambda keys, first, end, *, as_of: {'SH:600001': prices})
    inputs = OvernightDailyInputs(store, [])
    request = SimpleNamespace(instrument_code='600001.SH', signal_date=last, mode='TAIL_ENTRY')
    now = datetime.combine(last, datetime.min.time())
    tail, _ = inputs.load(request, now)
    request.mode = 'AFTER_CLOSE_HOLDING'
    after, _ = inputs.load(request, now)
    assert tail['day'] < str(last) == after['day']
    assert tail['values']['relative_momentum_20'] != after['values']['relative_momentum_20']


def test_daily_factors_change_holding_forecast_and_targets_use_separate_labels():
    days = [f'2026-08-{i:02}' for i in range(1, 29)]
    xs = {day: np.array([i / 100, .01, 1.]) for i, day in enumerate(days)}
    labels = [{'signalDate': day, 'features': [0.], 'actualNetReturn': i / 1000} for i, day in enumerate(days[:-1])]
    request = SimpleNamespace(signal_date=date.fromisoformat(days[-1]))
    def run():
        return daily_forecasts(request, {'day': days[-1]}, xs.get, {'OPEN': labels, 'CLOSE': [
            {**r, 'actualNetReturn': -r['actualNetReturn']} for r in labels]}, [0.])
    rising = run()
    xs[days[-1]][0] = -.1
    assert rising['OPEN']['expectedNetReturn'] > run()['OPEN']['expectedNetReturn']
    assert rising['CLOSE']['expectedNetReturn'] < 0 < rising['OPEN']['expectedNetReturn']
    assert rising['OPEN']['contributions']['relative_momentum_20'] > 0
