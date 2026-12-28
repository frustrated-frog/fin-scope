"""Signal-close participation and budget controls frozen in 32734bdc. Research only."""
from dataclasses import dataclass
from math import isfinite

import numpy as np

from ..paper import cross_experiment_archive as sealed
from . import early_accounts, income_protocol, income_review, income_scores, ledger
from . import quality_accounts, quality_scores, replay, signals

PRIMARY = "ADAPT"
ORIGINAL = income_protocol.PRIMARY
RULES = (PRIMARY, ORIGINAL, "UP_BETA", "CUT", "BETA", "STATIC")
LENGTH = 60


def betas(returns, levels):
    """OLS with an intercept on the same sixty observations used by the defensive score."""
    if (levels.shape != (LENGTH + 1,) or returns.ndim != 2 or returns.shape[0] != LENGTH
            or not np.isfinite(returns).all() or not np.isfinite(levels).all() or np.min(levels) <= 0):
        raise ValueError("市场敏感度需要 60 个完整交易日和前收")
    changes = levels[1:] / levels[:-1] - 1
    x = changes - changes.mean()
    variance = (x * x).sum()
    if variance <= 1e-12:
        raise ValueError("市场波动不足以估算敏感度")
    return (x[:, None] * (returns - returns.mean(axis=0))).sum(axis=0) / variance


def settings(rule, strong):
    if rule not in RULES:
        raise ValueError("未登记的行情参与规则")
    use_beta = rule == "BETA" or (strong and rule in (PRIMARY, "UP_BETA"))
    scale = 1.
    if rule == "STATIC":
        scale = .75
    elif not strong and rule in (PRIMARY, "CUT"):
        scale = .5
    return use_beta, signals.WEIGHT * scale


@dataclass(frozen=True)
class Signal:
    section: quality_scores.Section
    responsive: np.ndarray
    audit: dict

    def plan(self, key, held):
        use_beta, weight = settings(key, self.audit["market60"] >= 0)
        scores = self.responsive if use_beta else self.section.scores[ORIGINAL]
        return signals.ranks(self.section.frame, scores, held), weight


def signal(section, levels):
    beta = betas(section.frame.returns, levels)
    trend = float(levels[-1] / levels[0] - 1)
    if not isfinite(trend) or section.audit["market60"] != trend:
        raise ValueError("指数窗口与原始月末信号错位")
    # Remove only Q from the original Q + D + R. Keep the original ranking and buffers intact.
    rank = signals.percentile(-np.abs(beta - 1))
    scores = section.scores
    responsive = (3 * scores[ORIGINAL] - scores["QUIET"] + rank) / 3
    digest = sealed.digest(dict(codes=section.frame.codes.tolist(), scores=responsive.tolist()))
    return Signal(section, responsive, dict(section.audit, participationDigest=digest))


def frames(tape, history, name):
    samples = income_scores.frames(tape, history, name)
    return {i: signal(section, tape.index[i-LENGTH:i+1]) for i, section in samples.items()}


def accounts(account_type):
    groups = {}
    for key in RULES:
        group = {}
        for case, (_, friction, _) in replay.CASES.items():
            path = replay.Portfolio(key, case)
            path.account = account_type(path.capital, friction=friction, audit=True)
            group[case] = path
        groups[key] = group
    return groups


def launch(name, tape, samples, first, last, *, account_type=None):
    if name not in income_protocol.SPANS or first not in samples or not 0 < first < last < len(tape.days):
        raise ValueError("行情参与实验需要月末信号和实际成交区间")
    if account_type is None:
        account_type = ledger.Account if name == "latest" else income_review.RevisedAccount
    groups = accounts(account_type)
    paths = [path for group in groups.values() for path in group.values()]
    columns = {c: i for i, c in enumerate(tape.codes)}
    days = {day: i for i, day in enumerate(tape.days)}
    for i in range(first, last + 1):
        if i > first:
            for path in paths:
                path.account.step(tape, columns, i, path.orders.pop(i, ()))
        day = tape.days[i]
        if i == last or day[:7] == tape.days[i+1][:7]:
            continue
        sample = samples.get(i)
        if not sample or sample.audit["day"] != day:
            raise ValueError("缺少行情参与实验的月末信号")
        for key, group in groups.items():
            targets, weight = sample.plan(key, group["base"].account.positions)
            for path in group.values():
                if path.orders:
                    raise ValueError("月末信号之间存在未到期的委托")
                path.schedule(i, day, targets, sample.section.prices, weight, weight * .25)
    if any(path.orders for path in paths):
        raise ValueError("账户结束时仍有待执行的委托")
    metrics, books, checks = quality_accounts.results(groups, tape, first, last)
    checks["priceChecks"] = sum(early_accounts.check_prices(book, tape, days, columns)
                                for group in books.values() for book in group.values())
    if checks["priceChecks"] != checks["fills"]:
        raise ValueError("上涨参与研究有未核对价限的成交")
    return metrics, books, checks
