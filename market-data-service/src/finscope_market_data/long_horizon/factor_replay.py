"""Monthly scores on the unchanged dividend universe. Historical experiments only."""
from collections import Counter
from dataclasses import dataclass

from ..paper import cross_experiment_archive as sealed
from . import constrained, earnings_study, income_archive, income_audit, income_protocol as spec, income_review
from . import income_scores, participation_study, quality_archive, quality_prefix, quality_scores, replay


@dataclass(frozen=True)
class Section:
    original: quality_scores.Section
    scores: dict
    pools: dict
    audit: dict
    sectors: dict | None = None
    weights: dict | None = None

    @property
    def prices(self):
        return self.original.prices

    def choose(self, rule, held):
        return constrained.ranks(self.original.frame, self.scores[rule], held, eligible=self.pools.get(rule),
                                 buffered=rule != "UNBUFFERED")


def frames(tape, series, name, expected, section, data):
    samples = income_scores.frames(tape, series, name)
    if [s.audit for s in samples.values()] != expected:
        raise ValueError("基础股票池或原组合评分与冻结档不符")
    return {i: section(s, data) for i, s in samples.items()}


def era(name):
    if name not in spec.SPANS:
        raise ValueError("未登记的分红组合区间")
    return "middle" if name == "past" else name


def trials(root, directory, name, tape, samples, source, rules, check_only, *, inspect=None):
    restored = {(r["day"], r["code"]): r for r in tape.sources.get("restored", [])}
    original = income_archive.folder(root, revised=True)
    rows, checks = [], Counter()
    for row in source["launches"]:
        metrics, books, counts = earnings_study.launch(tape, samples, era(name), row["signal"], row["end"], rules=rules)
        participation_study.check_control(original, row, books, metrics)
        checks.update(counts)
        checks.update(controls=len(replay.CASES), dualLimits=income_review.check_limits(books, restored))
        details = inspect(name, len(rows), tape, books, metrics) if inspect else None
        proof = quality_archive.save_in(directory, books, check_only=check_only)
        rows.append(dict(proof=proof, source=row["proof"], days=row["days"], accounts=metrics))
        if details:
            rows[-1]["review"] = details
        del books
        if len(rows) == 1 or len(rows) % 10 == 0 or len(rows) == len(source["launches"]):
            print(name, len(rows), "起点", checks["accounts"], "本账", checks["fills"], "笔成交", flush=True)
    return dict(signals=[s.audit for s in samples.values()], trials=rows, checks=dict(checks))


def prefix(name, tape, samples, rules, day, full, audit):
    _, books, _ = earnings_study.launch(tape, samples, era(name), spec.SPANS[name][0], day, rules=rules)
    proof = quality_prefix.summarize(books, [s.audit for s in samples.values()], day)
    if proof != quality_prefix.summarize(full, audit, day):
        raise ValueError(f"{day} 删除未来数据后评分、交易或净值改变")
    return dict(through=day, paths=len(proof["books"]), digest=sealed.digest(proof))


def validate(directory, name, source, part, rules):
    checks, rows = part["checks"], part["trials"]
    paths = len(rules) * len(replay.CASES)
    if (len(rows) != len(source["launches"]) or checks["controls"] != len(rows) * len(replay.CASES)
            or checks["accounts"] != len(rows) * paths or checks["fills"] != checks["priceChecks"]
            or [r["day"] for r in part["signals"]] != [r["day"] for r in source["signals"]]
            or [p["through"] for p in part["prefixes"]] != list(income_audit.CUTOFFS[name])
            or any(p["paths"] != paths for p in part["prefixes"])):
        raise ValueError("独立账户、成交或截断日期与登记不符")
    for row, old in zip(rows, source["launches"], strict=True):
        if (row["days"] != old["days"] or row["source"] != old["proof"]
                or row["accounts"][spec.PRIMARY] != old["accounts"][spec.PRIMARY]):
            raise ValueError("原组合与冻结对照不符")
    quality_archive.check_books(directory, rows, checks, rules)
