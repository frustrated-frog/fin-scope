"""Earnings and peer improvement experiment. Independent cash accounts, no live or paper writes."""
import argparse
from collections import Counter
import logging
from pathlib import Path

from ..paper import cross_experiment_archive as sealed
from . import early_accounts, early_audit, earnings_archive as archive, earnings_inputs as inputs
from . import earnings_signals as model, income_archive, income_audit, income_market, income_notices
from . import income_protocol as spec, income_review, income_scores, participation_archive as store
from . import participation_notices, participation_study, quality_archive, quality_prefix, replay

LOG = logging.getLogger(__name__)


def prepare(root, raw, name):
    if name == "middle":
        return income_review.history(root, raw)
    if name == "latest":
        tape = income_notices.apply(raw)
        participation_notices.validate_tape(tape)
        return tape
    raise ValueError("盈利研究区间未登记")


def frames(tape, history, name, data, expected):
    original = income_scores.frames(tape, history, name)
    if [s.audit for s in original.values()] != expected:
        raise ValueError("盈利研究的基础截面与原档不符")
    return {i: model.section(s, data) for i, s in original.items()}


def launch(tape, samples, name, start, end, *, rules=model.RULES):
    account = income_review.RevisedAccount if name == "middle" else participation_notices.CashReview
    columns = {code: i for i, code in enumerate(tape.codes)}
    return early_accounts.launch(tape, samples, columns, tape.days.index(start), tape.days.index(end),
                                 rules, account_type=account)


def prefix(root, raw, prior, name, data, source, full, signals, day):
    short, _ = early_audit.truncate(raw, {}, day)
    tape = prepare(root, short, name)
    history = income_scores.history(tape, prior)
    original = [s for s in source["signals"] if s["day"] < day]
    samples = frames(tape, history, name, data.through(day), original)
    audit = [s.audit for s in samples.values()]
    _, books, _ = launch(tape, samples, name, spec.SPANS[name][0], day)
    actual = quality_prefix.summarize(books, audit, day)
    if actual != quality_prefix.summarize(full, signals, day):
        raise ValueError(f"{day} 移除未来数据后盈利分数或逐日账本不一致")
    LOG.info("%s 截断重算通过，%d 个月末，%d 条路径", day, len(audit), len(actual["books"]))
    return dict(through=day, paths=len(actual["books"]), signals=len(audit), digest=sealed.digest(actual))


def part(root, name, source, raw, prior, data, *, check_only):
    tape = prepare(root, raw, name)
    if name == "middle":
        income_notices.verify_resumptions(tape)
    if sealed.digest(tape.sources) != source["sourceDigest"]:
        raise ValueError("盈利研究行情与权益来源不一致")
    history = income_scores.history(tape, prior)
    samples = frames(tape, history, name, data, source["signals"])
    signals = [s.audit for s in samples.values()]
    restored = {(r["day"], r["code"]): r for r in tape.sources.get("restored", [])}
    old, directory = income_archive.folder(root, revised=True), archive.folder(root)
    trials, checks = [], Counter()
    for row in source["launches"]:
        metrics, books, counts = launch(tape, samples, name, row["signal"], row["end"])
        participation_study.check_control(old, row, books, metrics)
        checks.update(counts)
        checks.update(controls=len(replay.CASES), dualLimits=income_review.check_limits(books, restored))
        proof = quality_archive.save_in(directory, books, check_only=check_only)
        trials.append(dict(proof=proof, source=row["proof"], days=row["days"], accounts=metrics))
        del books
        if len(trials) == 1 or len(trials) % 5 == 0 or len(trials) == len(source["launches"]):
            LOG.info("%s %d 起点，%d 账户，%d 份逐笔对照", name, len(trials), checks["accounts"], checks["controls"])
    del samples, tape
    full = store.unpack(directory, trials[0]["proof"])
    prefixes = [prefix(root, raw, prior, name, data, source, full, signals, day)
                for day in income_audit.CUTOFFS[name]]
    result = dict(signals=signals, trials=trials, checks=dict(checks), prefixes=prefixes,
                  sourceDigest=source["sourceDigest"])
    return result, history


def run(root, *, check_only=False):
    current = store.parent(root)
    data, manifest = inputs.load(root, current)
    result, prior = {}, None
    for name in model.SPANS:
        LOG.info("载入 %s 行情，预定 %d 个起点", name, len(current["parts"][name]["launches"]))
        raw, _ = income_market.history(root) if name == "middle" else income_market.latest(root)
        result[name], prior = part(root, name, current["parts"][name], raw, prior, data, check_only=check_only)
        del raw
    archive.validate(root, current, result)
    item = store.finish(archive.folder(root) / "report.json", archive.identity(current, manifest), result, check_only)
    LOG.info("盈利加速与行业扩散逐笔核对完成 %s", item["digest"])
    for name, details in result.items():
        LOG.info("%s %s", name, details["checks"])
    return item


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="按预定区间、交易情景和历史截断点复核盈利加速与行业扩散")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    logging.basicConfig(level=logging.INFO)
    run(args.root, check_only=args.verify)
