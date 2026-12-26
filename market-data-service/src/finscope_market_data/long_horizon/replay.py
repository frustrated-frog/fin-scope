"""Continuous portfolios with a fixed time split and scheduled orders, isolated from PaperLab."""
from dataclasses import dataclass, field
from random import Random

from . import signals
from .execution import plan
from .ledger import Account
from .protocol import CAPITAL, CANDIDATES, FIRST_SIGNAL, MATCHES, PEER_SEED, signals as month_ends

CASES = {"base": (CAPITAL, 1, 1), "friction": (CAPITAL, 2, 1), "delay": (CAPITAL, 1, 2),
         "smaller": (100_000, 1, 1), "larger": (1_000_000, 1, 1)}


@dataclass
class Portfolio:
    key: str
    case: str = "base"
    peer: int | None = None
    orders: dict = field(default_factory=dict)
    pairs: dict = field(default_factory=dict)
    selections: list = field(default_factory=list)

    def __post_init__(self):
        self.capital, friction, self.lag = CASES[self.case]
        self.account = Account(self.capital, friction=friction, audit=self.peer is None and self.case == "base")
        self.rng = Random(f"{PEER_SEED}-{self.key}-{self.peer}")

    def schedule(self, i, day, targets, prices, weight=signals.WEIGHT, band=signals.WEIGHT * .25):
        book = self.account
        if len(set(targets)) != len(targets):
            raise ValueError("同一信号不能重复分配证券")
        self.orders[i + self.lag] = plan(day, targets, prices, book.positions, book.equity, weight, band,
                                         legacy=self.key in signals.LEGACY)
        if book.audit:
            self.selections.append(dict(day=day, targets=targets))


def portfolios():
    runs = {}
    for key in CANDIDATES:
        runs[key] = [Portfolio(key, case) for case in CASES] + [Portfolio(key, peer=j) for j in range(MATCHES)]
    for key in (*signals.ABLATIONS, *signals.LEGACY):
        runs[key] = [Portfolio(key)]
    return runs


def monthly(runs, frame, tape, i):
    day = tape.days[i]
    if len(frame.codes) < 100:
        raise ValueError(f"{day} 可交易截面不足 100 只")
    scores = signals.scores(frame, tape.valuations[day])
    prices = dict(zip(frame.codes.tolist(), frame.prices.tolist()))
    strata = signals.strata(frame)
    for key, score in scores.items():
        base = runs[key][0].account
        # Same ranked targets across all stress tests; only order sizes and implementation differ.
        targets = signals.ranks(frame, score, base.positions, buffered=key != "UNBUFFERED")
        for path in runs[key]:
            if path.peer is None:
                path.schedule(i, day, targets, prices)
            else:
                path.pairs = signals.paired(targets, strata, path.pairs, path.rng)
                path.schedule(i, day, list(path.pairs.values()), prices)
        runs[key][0].selections[-1].update(eligible=len(prices),
                                           missingValuations=sum(c not in tape.valuations[day] for c in prices))


def daily(runs, frame, day, i):
    inputs = signals.recovery_inputs(frame)
    for key in signals.LEGACY:
        path = runs[key][0]
        book = path.account
        details = {c: p.info(day) for c, p in book.positions.items()}
        result = signals.recovery(inputs, details, book.equity, control=key == "NO_CONFIRM")
        prices = {c: p.mark for c, p in book.positions.items() if not p.missing}
        prices.update(inputs["rawCloses"])
        path.schedule(i, day, result["ranked"], prices, min(result["maxWeight"], result["exposure"] / result["slots"]),
                      result["rebalanceBand"])


def replay(tape):
    first = tape.days.index(FIRST_SIGNAL)
    dates = set(month_ends(tape.days))
    columns = {code: j for j, code in enumerate(tape.codes)}
    runs = portfolios()
    paths = [path for group in runs.values() for path in group]
    for i in range(first, len(tape.days)):
        day = tape.days[i]
        if i > first:
            for path in paths:
                path.account.step(tape, columns, i, path.orders.pop(i, ()))
        if i < len(tape.days) - 1:
            frame = signals.sample(tape, i)
            if day in dates:
                monthly(runs, frame, tape, i)
            daily(runs, frame, day, i)
    return runs
