"""Pre-described follow-ups to an already opened holdout. Diagnostics cannot change v1 decisions."""
from collections import Counter
from math import sqrt

import numpy as np

from . import analysis, protocol, replay, signals, statistics, verify
from .archive import canonical, fingerprint

ALTERNATIVES = ("MISSING_LOW", "MISSING_HIGH", "EP_ONLY", "ROE_PROXY_ONLY")


def dependence(study, strategy):
    """Use the original ledger. Removing P&L contributions is not an investable rebalancing rule."""
    hold = study["periods"]["holdout"]
    start, end = hold["offset"], hold["until"]
    dates = study["dates"]
    boundary = statistics.month_points(dates[1:end + 1])[-1]
    if boundary <= start:
        raise ValueError("留出段缺少完整月份")
    nav = strategy["equity"]
    passive = study["passive"]
    leaders = strategy["windows"]["holdout"]["leaders"]
    series = np.asarray([nav[start:end + 1], passive[start:end + 1], study["index"][start:end + 1]])
    returns = np.diff(series, axis=1) / series[:, :-1]
    relative = returns[0] - returns[1]

    def mean(mask):
        values = returns[:, mask]
        if not values.shape[1]:
            return dict(days=0)
        return dict(days=values.shape[1], strategy=float(values[0].mean()), passive=float(values[1].mean()))

    return dict(completeThrough=dates[boundary], completeNet=statistics.change(nav, start, boundary),
                completePassive=statistics.change(passive, start, boundary),
                partialDays=end - boundary, partialNet=statistics.change(nav, boundary, end),
                partialPassive=statistics.change(passive, boundary, end),
                leaderCount=len(leaders), withoutLeaders=strategy["windows"]["holdout"]["net"]
                - sum(r["contribution"] for r in leaders),
                trackingError=float(np.std(relative, ddof=1) * sqrt(242)) if len(relative) > 1 else None,
                up=mean(returns[2] > 0), down=mean(returns[2] < 0))


def variations(frame, valuations):
    quiet = signals.scores(frame, valuations)["L1"]
    ep, roe = signals.value_components(frame.codes, valuations)
    missing = np.array([c not in valuations for c in frame.codes])
    value = (ep + roe) / 2
    return missing, dict(
        MISSING_LOW=(quiet + np.where(missing, 0., value)) / 2,
        MISSING_HIGH=(quiet + np.where(missing, 1., value)) / 2,
        EP_ONLY=(quiet + ep) / 2,
        ROE_PROXY_ONLY=(quiet + roe) / 2,
    )


def challenge(tape, reference):
    """Same calendar, raw execution and cash constraints. Only change the valuation component."""
    first = tape.days.index(protocol.FIRST_SIGNAL)
    columns = {code: i for i, code in enumerate(tape.codes)}
    dates = set(protocol.signals(tape.days))
    cases = {key: replay.Portfolio(key) for key in ALTERNATIVES}
    exposure, different = {}, Counter()
    reference_targets = {r["day"]: set(r["targets"]) for r in reference.selections}
    for i in range(first, len(tape.days)):
        day = tape.days[i]
        if i > first:
            for path in cases.values():
                path.account.step(tape, columns, i, path.orders.pop(i, ()))
        if day not in dates:
            continue
        frame = signals.sample(tape, i)
        prices = dict(zip(frame.codes.tolist(), frame.prices.tolist()))
        missing, scores = variations(frame, tape.valuations[day])
        absent = set(frame.codes[missing])
        year = tape.days[i + 1][:4]
        totals = exposure.setdefault(year, Counter())
        targets = reference_targets[day]
        totals.update(eligible=len(frame.codes), missing=len(absent), selected=len(targets),
                      missingSelected=len(absent & targets))
        for key, path in cases.items():
            names = signals.ranks(frame, scores[key], path.account.positions)
            different[key] += int(set(names) != targets)
            path.schedule(i, day, names, prices)
    bounds = statistics.intervals(tape.days[first + 1:])
    summary = {}
    for key, path in cases.items():
        book = path.account
        data = dict(orders=book.events, selections=path.selections, capital=path.capital,
                    contributions=book.contributions, curve=book.curve)
        verify.account(data, tape, first)
        nav = analysis.wealth(path)
        windows = {name: analysis.performance(path, start, end, nav) for name, (start, end) in bounds.items()}
        summary[key] = dict(changedMonths=different[key], windows=windows, digest=fingerprint(canonical(data)))
    return dict(coverage=exposure, variants=summary, months=len(dates))
