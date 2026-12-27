"""Rebuild a continuous weekly path and independent fixed re-fit paths before scoring any prices."""
from finscope_market_data.overnight import morning_call_balance as balance, morning_intraday_replay as replay
from finscope_market_data.overnight import morning_intraday_review as review, morning_scan_replay as scan
from finscope_market_data.overnight import morning_weekly_review as weekly, morning_weekly_schedule as schedule


def _decision(issued, previous):
    latest = replay._latest(issued)
    original = {code: row['base'] for code, row in latest.items()}
    scores, difference, status = balance.decide(original, previous)
    return dict(base=original, scores=scores, difference=difference, status=status)


def _freeze(aligned, plan):
    weekly_count = 0
    counts = [0] * len(schedule.OFFSETS)
    decisions = []
    for entries, step in zip(aligned, plan, strict=True):
        # Selected weekly fits change offset, but neither unpriced rows nor a new week reset the count.
        selected = _decision(entries[step['offset']]['issued'], weekly_count)
        weekly_count = selected['difference']
        fixed = [_decision(row['issued'], count) for row, count in zip(entries, counts, strict=True)]
        counts = [record['difference'] for record in fixed]
        decisions.append(dict(day=step['day'], weekly=selected, fixed=fixed))
    return decisions


def _compare(rows, decision):
    matched = [{**r, 'base': decision['base'][r['code']], 'score': decision['scores'][r['code']]}
               for r in rows]
    return {target: review.daily(matched, target, 'base', 'score') for target in scan.TARGETS}


def _mode(report, mode, plan):
    histories = [s['groups'][mode]['days'] for s in report['schedules']]
    aligned = list(zip(*histories, strict=True))
    decisions = _freeze(aligned, plan)
    batches = []
    for index, (entries, step, record) in enumerate(zip(aligned, plan, decisions, strict=True), scan.WARMUP):
        # Verify the full issue order, same-cutoff control, target dates and labels across all fits.
        rows = weekly._settle(report['lists'][mode], index, entries, {'probabilities': {}}, step)
        batches.append([_compare(rows, decision) for decision in [record['weekly'], *record['fixed']]])
    result = {}
    for target in scan.TARGETS:
        primary = review.summarize([[batch[0][target]] for batch in batches])
        fixed = review.summarize([[entry[target] for entry in batch[1:]] for batch in batches])
        result[target] = dict(weekly=primary, fixed=fixed)
    return dict(days=decisions, summary=result)


def audit(report):
    plan = schedule.plan(report)
    modes = {mode: _mode(report, mode, plan) for mode in report['lists']}
    return dict(version=balance.VERSION, origin='REPLAY', eligible=False, prospective=False,
                calibrated=False, resamples=review.RESAMPLES, plan=plan, modes=modes)
