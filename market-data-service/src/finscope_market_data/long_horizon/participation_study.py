"""Rebuild six fixed rules for three independent eras with original execution controls."""
import argparse
from collections import Counter
import logging
from pathlib import Path

from ..paper import cross_experiment_archive as sealed
from . import income_archive, income_market, income_notices, income_protocol as spec
from . import income_review, income_scores, participation as rules, participation_archive as store
from . import quality_archive, replay

LOG = logging.getLogger(__name__)


def check_control(directory, source, books, metrics):
    old = store.unpack(directory, source["proof"])[rules.ORIGINAL]
    if (set(old) != set(replay.CASES) or old != books[rules.ORIGINAL]
            or metrics[rules.ORIGINAL] != source["accounts"][rules.ORIGINAL]):
        raise ValueError(f'{source["signal"]} 原始三项等权未能逐笔复现')


def part(root, name, source, tape, history, *, check_only):
    if sealed.digest(tape.sources) != source["sourceDigest"]:
        raise ValueError("行情参与研究行情与权益来源不一致")
    samples = rules.frames(tape, history, name)
    if [s.section.audit for s in samples.values()] != source["signals"]:
        raise ValueError("行情参与研究的基础截面与原档不符")
    days = {day: i for i, day in enumerate(tape.days)}
    restored = {(r["day"], r["code"]): r for r in tape.sources.get("restored", [])}
    old = income_archive.folder(root, revised=True)
    rows, checks = [], Counter()
    for row in source["launches"]:
        metrics, books, counts = rules.launch(name, tape, samples, days[row["signal"]], days[row["end"]])
        check_control(old, row, books, metrics)
        checks.update(counts)
        checks.update(controls=len(replay.CASES), dualLimits=income_review.check_limits(books, restored))
        proof = quality_archive.save_in(store.folder(root), books, check_only=check_only)
        rows.append(dict(proof=proof, source=row["proof"], accounts=metrics))
        del books
        if len(rows) == 1 or len(rows) % 10 == 0 or len(rows) == len(source["launches"]):
            LOG.info("%s %d 起点，%d 账户，%d 份逐笔对照", name, len(rows), checks["accounts"], checks["controls"])
    return dict(signals=[s.audit for s in samples.values()], trials=rows, checks=dict(checks),
                sourceDigest=source["sourceDigest"])


def run(root, *, check_only=False):
    current = store.parent(root)
    result = {}
    tape, _ = income_market.history(root)
    tape = income_review.history(root, tape)
    income_notices.verify_resumptions(tape)
    history = income_scores.history(tape)
    for name in spec.SPANS:
        if name == "latest":
            del tape
            tape, _ = income_market.latest(root)
            tape = income_notices.apply(tape)
            history = income_scores.history(tape, history)
        result[name] = part(root, name, current["parts"][name], tape, history, check_only=check_only)
    store.validate(root, current, result)
    item = store.finish(store.folder(root) / "report.json", store.identity(current), result, check_only)
    LOG.info("行情参与逐笔核对完成 %s", item["digest"])
    for name, data in result.items():
        LOG.info("%s %s", name, data["checks"])
    return item


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="按预定月份和交易情景复核上涨参与及回撤控制")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    logging.basicConfig(level=logging.INFO)
    run(args.root, check_only=args.verify)
