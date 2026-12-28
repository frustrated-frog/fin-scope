"""Separate notice sensitivity on the first sealed experiment. Never revise its returns in place."""
import argparse
from collections import Counter
from pathlib import Path

from ..paper import cross_experiment_archive as sealed
from . import income_market, income_notices, income_review, income_scores, participation as rules
from . import participation_archive as store, participation_notices as notices, quality_archive, replay, verify


def identity(study):
    policy = dict(rights=[(*k, *v) for k, v in notices.RIGHTS.items()], cash=notices.CASH, code=notices.HALT,
                  record=notices.RECORD, ex=notices.EX, resumed=notices.RESUME)
    return dict(version="participation-events-v1", study=study["digest"], inputs=sealed.digest(policy))


def inspect(root, study):
    counts, affected = Counter(), {}
    for name, part in study["result"].items():
        for i, row in enumerate(part["trials"]):
            if not any(v["pending"] for g in row["accounts"].values() for v in g.values()):
                continue
            books = store.unpack(store.folder(root), row["proof"])
            for key, group in books.items():
                for case, book in group.items():
                    rights, quantity = notices.examine(book)
                    counts.update(rights)
                    if quantity:
                        if name != "latest" or key != "BETA":
                            raise ValueError("存在未登记的停牌分配对照组")
                        affected.setdefault(i, {})[case] = quantity
    if (counts != {"600089": 80, "600118": 40, "601108": 20} or set(affected) != set(range(5))
            or any(cases.keys() != replay.CASES.keys() for cases in affected.values())):
        raise ValueError("首版异常记录与待核范围不一致")
    return dict(counts), affected


def compare(old, new, quantity):
    corrections = [e for e in new["orders"] if e["kind"] in ("HALT_CASH", "RESUMED")]
    if ([e["kind"] for e in corrections] != ["HALT_CASH", "RESUMED"]
            or any(e["code"] != notices.HALT for e in corrections)
            or [e["day"] for e in corrections] != [notices.EX, notices.RESUME]
            or verify.cents(corrections[0]["credited"]) != quantity * 4):
        raise ValueError("停牌应收与登记日持股数量不符")
    def trades(path):
        return [e for e in path["orders"] if e["kind"] in ("BUY", "SELL")]

    before = [r for r in old["curve"] if r["day"] < notices.EX]
    if before != new["curve"][:len(before)]:
        raise ValueError("停牌分红复查改变了除息前的日账")
    for x, y in zip(old["curve"][len(before):], new["curve"][len(before):], strict=True):
        if x["day"] > notices.RESUME:
            break
        if x["cash"] != y["cash"] or verify.cents(y["receivable"] - x["receivable"]) != quantity * 4:
            raise ValueError("应收不得提前增加可用资金")
    return dict(quantity=quantity, credited=corrections[0]["credited"], tradesChanged=trades(old) != trades(new),
                targetsChanged=old["selections"] != new["selections"])


def recalculate(root, source, trial, samples, tape, affected, *, check_only):
    output = []
    for i, cases in affected.items():
        row, original = source["launches"][i], trial["trials"][i]
        first, end = tape.days.index(row["signal"]), tape.days.index(row["end"])
        old = store.unpack(store.folder(root), original["proof"])
        metrics, books, checks = rules.launch("latest", tape, samples, first, end, account_type=notices.CashReview)
        if any(books[k] != old[k] for k in rules.RULES if k != "BETA"):
            raise ValueError("停牌分配复查改变了其他组的订单或持仓")
        changes = {}
        for case, qty in cases.items():
            difference = compare(old["BETA"][case], books["BETA"][case], qty)
            changes[case] = dict(difference, before=original["accounts"]["BETA"][case],
                                 after=metrics["BETA"][case])
        proof = quality_archive.save_in(store.folder(root) / "cash", books, check_only=check_only)
        output.append(dict(signal=row["signal"], end=row["end"], proof=proof, source=original["proof"],
                           accounts=checks["accounts"], cases=changes))
        del old, books
    return output


def run(root, *, check_only=False):
    current = store.parent(root)
    study = store.read(root, current)
    if not study:
        raise ValueError("缺少行情参与首版账本")
    rights, affected = inspect(root, study)
    history, _ = income_market.history(root)
    prior = income_scores.history(income_review.history(root, history))
    del history
    tape, _ = income_market.latest(root)
    tape = income_notices.apply(tape)
    notices.validate_tape(tape)
    samples = rules.frames(tape, income_scores.history(tape, prior), "latest")
    trial = study["result"]["latest"]
    if sealed.digest(tape.sources) != trial["sourceDigest"] or [s.audit for s in samples.values()] != trial["signals"]:
        raise ValueError("停牌应收复核改变了行情、公告或月末信号")
    details = recalculate(root, current["parts"]["latest"], trial, samples, tape, affected, check_only=check_only)
    item = store.finish(store.folder(root) / "notices.json", identity(study),
                        dict(rights=rights, cash=details), check_only)
    print(item["digest"], rights, details[0]["cases"]["base"])
    return item


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="逐笔核对行情参与账户的配股和停牌现金分配")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.root, check_only=args.verify)
