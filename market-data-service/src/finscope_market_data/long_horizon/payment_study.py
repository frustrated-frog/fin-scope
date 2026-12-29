"""Replay the original score and weight receipts with matched dividends available after the payment close."""
import argparse
from collections import Counter
from pathlib import Path
from time import perf_counter

from . import continuous_report, continuous_study as original, dividend_payments
from . import participation_archive as store, payment_source as inputs, verify

SOURCE = "b24ed9038c50a2d58a78b2a3f168e0bdfead502c3efc64fa27527abaea4d086d"
KEY = dict(inputs.KEY, dividends=SOURCE)


def compare(new, old, payments):
    rows, previous = new["curve"], old["curve"]
    first = next((i for i, r in enumerate(rows) if r.get("settled")), len(rows))
    if (len(rows) != len(previous) or rows[:first] != previous[:first]
            or new["contributions"][:first+1] != old["contributions"][:first+1]):
        raise ValueError("首次到账前已出现持有或损益差异")
    if first < len(rows):
        before, after = previous[first], rows[first]
        moved = verify.cents(after["settled"])
        if (after["equity"] != before["equity"] or verify.cents(after["cash"]) - verify.cents(before["cash"]) != moved
                or verify.cents(before["receivable"]) - verify.cents(after["receivable"]) != moved):
            raise ValueError("首次到账改变当日权益或现金不平")
    credits = [(r["day"], r["code"], verify.cents(r["credited"])) for r in new["orders"] if r.get("credited")]
    paid = sum(verify.cents(r.get("settled", 0)) for r in rows)
    eligible = [v for d, c, v in credits if (d, c) in payments.paydays]
    if paid != sum(eligible) or sum(v for _, _, v in credits) - paid != verify.cents(rows[-1]["receivable"]):
        raise ValueError("派发与期末应收无法核对")
    changed = sum(a["targets"] != b["targets"] for a, b in zip(new["selections"], old["selections"], strict=True))
    return dict(settled=paid / 100, confirmed=len(eligible), credits=len(credits), changed=changed,
                newEvents=sum((d, c) not in payments.events for d, c, _ in credits))


def run(root, *, check_only=False):
    started = perf_counter()
    events, source = inputs.read(root)
    if source["digest"] != SOURCE:
        raise ValueError("二次来源与封存资料不符")
    base = original.folder(root)
    old = store.read_file(base / "report.json", original.KEY)
    if not old or old["digest"] != continuous_report.SOURCE:
        raise ValueError("原始一次入金账户不一致")
    saved = old["result"]
    payments = dividend_payments.Payments(events, source["result"], saved["dates"][1:])
    result, books = original.simulate(root, payments=payments)
    if any(result[k] != saved[k] for k in ("controls", "refs", "dates")):
        raise ValueError("再投资试验的对照、基准或期间变化")
    result["evidence"] = payments.evidence()
    total = count = 0
    for rule, group in books.items():
        previous = store.unpack(base, saved["proofs"][rule])
        for case, book in group.items():
            values = compare(book, previous[case], payments)
            result["metrics"][rule][case].update(values)
            total += verify.cents(values["settled"])
            count += values["confirmed"]
    if total != result["checks"]["settledCents"] or count != result["checks"]["payments"]:
        raise ValueError("账户合计派发与逐笔复算不一致")
    item = original.publish(inputs.folder(root), KEY, result, books, check_only)
    print(item["digest"], result["checks"], dict(Counter(payments.reasons.values())),
          round(perf_counter() - started, 2), "秒")
    return item


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="派息日收盘到账后的现金与持仓复算")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.root, check_only=args.verify)
