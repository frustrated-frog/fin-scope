"""Seal the market comparison beside the original forecasts. Read no outcomes or later quotes."""
from datetime import datetime, timedelta
import json

from finscope_market_data.overnight import morning_market_inputs as inputs, morning_market_shift as shift
from finscope_market_data.overnight import morning_price_marks, morning_rank_forward
from finscope_market_data.overnight.return_distribution import digest
from finscope_market_data.overnight.tail_selection import CUTOFFS

VERSION = 'overnight-morning-market-forward-v1'


def timely(job, through):
    return job.get('phase') == 'PREDICT' and morning_rank_forward.timely(job, through, field='morningMarket')


def previous(db, signal, cost):
    """Carry all calls, including missing settlements. Never restart at the display window boundary."""
    before = datetime.fromisoformat(f'{signal}T00:00')
    jobs = db.execute("""SELECT key,payload FROM overnight_automation_job
                         WHERE key<? AND key LIKE ? AND json_type(payload,'$.shadowStudy.morningMarket')='object'
                         ORDER BY key DESC""", (signal, f'%|TAIL|{CUTOFFS[-1]}'))
    for key, raw in jobs:
        job = json.loads(raw)
        study = job['shadowStudy']
        item = study['morningMarket']
        if item['version'] != VERSION or (study['costBps'] != cost and item['costBps'] != cost):
            continue
        deadline = datetime.fromisoformat(f"{job['signalDate']}T{CUTOFFS[-1]}") + timedelta(minutes=5)
        if job['status'] != 'COMPLETED' or datetime.fromisoformat(job['finishedAt']) >= deadline:
            continue
        if (not timely(job, before) or key != job['key'] or item['day'] != job['signalDate']
                or item['costBps'] != cost or study['costBps'] != cost
                or item['origin'] != 'FORWARD' or item['eligible'] is not False or item['policy'] != shift.VERSION
                or study['origin'] != 'FORWARD' or study['morningPool']['fingerprint'] != item['parents'][CUTOFFS[-1]]
                or digest({k: v for k, v in item.items() if k != 'fingerprint'}) != item['fingerprint']):
            raise ValueError('Invalid previous market comparison')
        return {k: item[k] for k in ('day', 'difference', 'fingerprint')}
    return None


def _decision(signal, cost, studies, context, prior):
    morning_rank_forward.cohort(signal, studies, cost)
    if any(studies[cut].get('morningPriceVersion') != morning_price_marks.VERSION for cut in CUTOFFS):
        raise ValueError('Missing independent morning settlement parent')
    # The adjustment shrinks each complete raw list before taking the later forecast per stock.
    issued = [dict(code=r['code'], base=r['probability'], cutoff=cut)
              for cut in CUTOFFS for r in studies[cut]['morningMove']['rows']]
    breadth, activity = inputs.values(context, signal)
    values, difference, status = shift.decide(issued, breadth, activity, prior['difference'] if prior else 0)
    return dict(version=VERSION, policy=shift.VERSION, origin='FORWARD', eligible=False, day=signal, costBps=cost,
                parents={cut: studies[cut]['morningPool']['fingerprint'] for cut in CUTOFFS},
                context=context, prior=prior, probabilities=values, difference=difference, status=status)


def capture(store, decision, current, clock, directories, slots):
    if (not directories or decision.strftime('%H:%M:%S') != CUTOFFS[-1] + ':00'
            or current.get('origin') != 'FORWARD' or not current.get('morningPool')):
        return None
    deadline = decision + timedelta(minutes=5)
    if clock() >= deadline - timedelta(seconds=2):
        return None
    signal, cost = str(decision.date()), current['costBps']
    with store.connect() as db:
        db.execute('BEGIN')
        early = morning_rank_forward.first_study(db, signal)
        if not early:
            return None
        prior = previous(db, signal, cost)
        context = inputs.capture(db, signal, directories, slots)
    studies = {CUTOFFS[0]: early, CUTOFFS[-1]: current}
    value = _decision(signal, cost, studies, context, prior)
    sealed = clock()
    if not datetime.fromisoformat(current['computedAt']) <= sealed < deadline:
        return None
    value['sealedAt'] = sealed.isoformat()
    return {**value, 'fingerprint': digest(value)}


def verified(db, signal, studies, cost):
    """Check the same parent forecasts, window, scan history and prior call balance at settlement."""
    current = studies[CUTOFFS[-1]]
    value = current['morningMarket']
    decision = datetime.fromisoformat(f'{signal}T{CUTOFFS[-1]}')
    sealed = datetime.fromisoformat(value['sealedAt'])
    if not datetime.fromisoformat(current['computedAt']) <= sealed < decision + timedelta(minutes=5):
        raise ValueError('Invalid morning market timestamp')
    expected = _decision(signal, cost, studies, value['context'], previous(db, signal, cost))
    expected['sealedAt'] = value['sealedAt']
    if value != {**expected, 'fingerprint': digest(expected)}:
        raise ValueError('Invalid morning market comparison')
    return value
