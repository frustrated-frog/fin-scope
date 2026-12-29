"""Cash-only launches, including full order and position proofs for every stress book."""
from collections import Counter

from . import analysis, quality_scores, replay, signals, verify


def reconcile(data, case, tape, start, end):
    capital, friction, delay = replay.CASES[case]
    if data["capital"] != capital or len(data["curve"]) != end - start:
        raise ValueError("账户本金或期限与预设情景不符")
    counts = verify.account(data, tape, start, friction=friction, delay=delay)
    counts["accounts"] += 1
    return counts


def record(path):
    book = path.account
    return dict(capital=path.capital, orders=book.events, contributions=book.contributions,
                curve=book.curve, selections=path.selections)


def results(paths, tape, start, end):
    accounts, evidence, checks = {}, {}, Counter()
    for key, group in paths.items():
        accounts[key], evidence[key] = {}, {}
        for case, path in group.items():
            data = record(path)
            if data["selections"] != group["base"].selections:
                raise ValueError("同一规则不同情景须使用相同目标")
            checks.update(reconcile(data, case, tape, start, end))
            metrics = analysis.performance(path, 0, end - start, analysis.wealth(path))
            metrics["basisGaps"] = analysis.totals(data["curve"])["basisGaps"]
            accounts[key][case] = metrics
            evidence[key][case] = data
    return accounts, evidence, checks


def launch(tape, samples, columns, start, end, *, rules=quality_scores.RULES, account_type=None):
    if start not in samples or not 0 < start < end < len(tape.days):
        raise ValueError("独立现金账户必须有起始信号和后续交易日")
    if not rules or len(set(rules)) != len(rules):
        raise ValueError("账户比较需要独立规则")
    groups = {key: {case: replay.Portfolio(key, case) for case in replay.CASES} for key in rules}
    paths = [path for group in groups.values() for path in group.values()]
    for path in paths:
        if account_type is not None:
            path.account = account_type(path.capital, friction=replay.CASES[path.case][1])
        path.account.audit = True
    for i in range(start, end + 1):
        if i > start:
            for path in paths:
                path.account.step(tape, columns, i, path.orders.pop(i, ()))
        if i == end or tape.days[i][:7] == tape.days[i + 1][:7]:
            continue
        sample = samples.get(i)
        if not sample or sample.audit["day"] != tape.days[i]:
            raise ValueError("缺少对应月末质量成长信号")
        weights = getattr(sample, "weights", None)
        for key, group in groups.items():
            weight = weights[key] if weights is not None else signals.WEIGHT
            if not 0 < weight <= signals.WEIGHT:
                raise ValueError("研究权重无效或超过原始单只上限")
            targets = sample.choose(key, group["base"].account.positions)
            for path in group.values():
                path.schedule(i, tape.days[i], targets, sample.prices, weight, weight * .25)
    return results(groups, tape, start, end)
