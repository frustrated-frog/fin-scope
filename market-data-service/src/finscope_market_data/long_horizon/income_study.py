"""Independent multi-era cash launches. No live state, network, forecasts or job registration."""
import argparse
from collections import Counter
import logging
from pathlib import Path

from ..paper import cross_experiment_archive as sealed
from . import early_accounts, early_study, income_archive, income_evidence, income_execution
from . import income_market, income_notices, income_protocol as spec, income_review, income_scores, ledger
from . import quality_archive, quality_evidence, statistics

LOG = logging.getLogger(__name__)


def part(root, name, tape, references, history, *, check_only, revised=False):
    first, last, _, _ = spec.SPANS[name]
    offset = tape.days.index(first)
    dates = list(tape.days[offset:tape.days.index(last)+1])
    refs = {k: path[offset:offset + len(dates)].tolist() for k, path in references.items()
            if name != "past" or k != "512890"}
    samples = income_scores.frames(tape, history, name)
    signals = [s.audit for s in samples.values()]
    columns = {code: i for i, code in enumerate(tape.codes)}
    checks, rows, nav, seats = Counter(), [], {}, {}
    account_type = ledger.Account if name == "latest" else income_execution.HistoricalAccount
    if revised and name != "latest":
        account_type = income_review.RevisedAccount
    restored = {(r["day"], r["code"]): r for r in tape.sources.get("restored", []) if first < r["day"] <= last}
    if revised:
        checks["ticks"] = len(restored)
    LOG.info("%s 已完成 %s 次截面，准备逐笔核验", name, len(samples))
    for kind, a, b in spec.windows(name, dates):
        accounts, books, audit = early_accounts.launch(tape, samples, columns, offset + a, offset + b, spec.RULES,
                                                       account_type=account_type)
        checks.update(audit)
        if revised:
            checks["dualLimits"] += income_review.check_limits(books, restored)
            checks["haltBonus"] += sum(e["kind"] == "HALT_BONUS" for group in books.values()
                                       for book in group.values() for e in book["orders"])
        if kind == "full":
            for rule, group in books.items():
                path = group["base"]
                nav[rule] = [path["capital"], *(r["equity"] for r in path["curve"])]
                choices = path["selections"]
                seats[rule] = dict(total=sum(len(r["targets"]) for r in choices),
                                   paid=sum(len(set(r["targets"]) & s.available)
                                            for r, s in zip(choices, samples.values(), strict=True)))
            del path, group
        proof = quality_archive.save_in(income_archive.folder(root, revised=revised), books, check_only=check_only)
        rows.append(dict(kind=kind, signal=dates[a], start=dates[a+1], end=dates[b], days=b-a,
                         accounts=accounts, references={k: statistics.change(v, a, b) for k, v in refs.items()},
                         proof=proof, issues=early_study.issues(books, revised=True)))
        del books
        if kind == "full" or len(rows) % 10 == 0:
            LOG.info("%s 已核验 %d 个起点、%d 套账户、%d 笔成交", name, len(rows), checks["accounts"], checks["fills"])
    nav.update(refs)
    years = quality_evidence.yearly(dates, nav)
    tests = quality_evidence.compare(dates, nav, signals, family=spec.pairs(name), endpoints=spec.endpoints(name, dates))
    return dict(sourceDigest=sealed.digest(tape.sources), dates=dates, nav=nav, checks=dict(checks), launches=rows,
                years=years, selections=seats, signals=signals, comparison=tests,
                summary=income_evidence.summary(name, rows, signals, nav, years))


def run(root, *, check_only=False, revised=False):
    prior = income_archive.read(root) if revised else None
    if revised and not prior:
        raise ValueError("复核需先封存派现强度首版")
    inputs = income_archive.proof(root)
    parts = {}
    tape, refs = income_market.history(root)
    if revised:
        tape = income_review.history(root, tape)
    previous = income_scores.history(tape)
    for name in ("past", "middle"):
        parts[name] = part(root, name, tape, refs, previous, check_only=check_only, revised=revised)
    if revised:
        income_notices.verify_resumptions(tape)
    del tape, refs
    tape, refs = income_market.latest(root)
    if revised:
        tape = income_notices.apply(tape)
    history = income_scores.history(tape, previous)
    parts["latest"] = part(root, "latest", tape, refs, history, check_only=check_only, revised=revised)
    for (name, key), value in income_evidence.adjusted(parts).items():
        parts[name]["comparison"]["tests"][key]["adjusted"] = value
    return income_archive.finish(root, dict(inputs=inputs, parts=parts), check_only=check_only, prior=prior)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="完整重算派现与市场调整强度，按三段分别记账")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    cli.add_argument("--reviewed", action="store_true", help="用实施公告、停复牌和复权因子交叉复核首版")
    args = cli.parse_args()
    logging.basicConfig(level=logging.INFO)
    output = run(args.root, check_only=args.verify, revised=args.reviewed)
    LOG.info("三段独立核对完成 %s", output["digest"])
    for label, report in output["parts"].items():
        LOG.info("%s %s", label, report["checks"])
