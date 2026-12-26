"""Execution sensitivity of a single frozen list. Never choose a delay from the results."""
import argparse
from collections import Counter
from datetime import datetime
import gzip
import json
import logging
from pathlib import Path

from ..paper import cross_experiment_archive as sealed
from . import analysis, archive, early_accounts, income_archive, income_market, income_notices
from . import income_protocol as spec, income_review, ledger, quality_accounts, quality_archive
from . import quality_attribution, replay, verify

LOG = logging.getLogger(__name__)
GRID = {f"cost{cost}_day{lag}": (cost, lag) for cost in (1, 2) for lag in range(1, 6)}
CONTROLS = {"cost1_day1": "base", "cost1_day2": "delay", "cost2_day1": "friction"}


def folder(root):
    return income_archive.folder(root, revised=True) / "opening-stress-v1"


def identity(current):
    return dict(version="opening-stress-v1", study=current["digest"], rule=spec.PRIMARY, plan="c54f5438",
                grid={k: list(v) for k, v in GRID.items()})


def replay_one(tape, days, columns, selected, first, last, account_type):
    # Use the signal close, never the opening price or the later holdings of the archived account.
    targets = {s["day"]: s["targets"] for s in selected}
    expected = [tape.days[i] for i in range(first, last) if tape.days[i][:7] != tape.days[i+1][:7]]
    if list(targets) != expected or len(expected) != len(selected):
        raise ValueError("主组合缺少原始月末目标名单")
    paths = {}
    for key, (friction, delay) in GRID.items():
        book = replay.Portfolio(spec.PRIMARY, "base" if friction == 1 else "friction")
        book.account = account_type(book.capital, friction=friction, audit=True)
        book.lag = delay
        paths[key] = book
    for i in range(first, last + 1):
        if i > first:
            for path in paths.values():
                path.account.step(tape, columns, i, path.orders.pop(i, ()))
        day = tape.days[i]
        if day not in targets:
            continue
        prices = {code: float(tape.bars[i, columns[code]]["close"]) for code in targets[day]}
        if any(price <= 0 for price in prices.values()):
            raise ValueError("选股信号缺少原始收盘价")
        for path in paths.values():
            if path.orders:
                raise ValueError("两个信号的开盘委托重叠")
            path.schedule(i, day, targets[day], prices)
    results, records, checks = {}, {}, Counter()
    for key, path in paths.items():
        friction, delay = GRID[key]
        record = quality_accounts.record(path)
        if path.orders or record["selections"] != selected or len(record["curve"]) != last - first:
            raise ValueError("执行压力改变目标名单、评估期限或遗漏委托")
        counts = verify.account(record, tape, first, friction=friction, delay=delay)
        verified = early_accounts.check_prices(record, tape, days, columns)
        if counts["fills"] != verified:
            raise ValueError("交易价格检查遗漏")
        checks.update(counts)
        checks.update(accounts=1, priceChecks=verified)
        stats = analysis.totals(record["curve"])
        metrics = analysis.performance(path, 0, last - first, analysis.wealth(path))
        metrics.update(basisGaps=stats["basisGaps"], unresolved=stats["unresolved"] + stats["writeDowns"])
        results[key], records[key] = metrics, record
    return results, records, checks


def check_control(records, original):
    for key, earlier in CONTROLS.items():
        if records[key] != original[earlier]:
            raise ValueError(f"执行时点第 {GRID[key][1]} 天未逐笔重现原始账本")


def summarize(name, rows, trials):
    output = {}
    fund = spec.SPANS[name][2]
    for key, (friction, delay) in GRID.items():
        full = trials[0]["accounts"][key]
        years = [trial["accounts"][key] for trial in trials[1:]]
        differences = {k: full["net"] - rows[0]["references"][k] for k in (fund, "510300")}
        wins = {k: sum(x["net"] > row["references"][k] for row, x in zip(rows[1:], years, strict=True))
                for k in differences}
        pending = sum(row["accounts"][key]["pending"] > 0 for row in trials)
        unresolved = sum(row["accounts"][key]["unresolved"] for row in trials)
        output[key] = dict(friction=friction, delay=delay, full=full, gaps=differences, leads=min(differences.values()) > 0,
                           wins=wins, losses=sum(x["net"] < 0 for x in years), minimum=min(x["net"] for x in years),
                           pending=pending, unresolved=unresolved, count=len(years))
    return output


def part(root, tape, name, base, *, check_only):
    if sealed.digest(tape.sources) != base["sourceDigest"]:
        raise ValueError("时点压力的行情与权益来源不一致")
    account_type = ledger.Account if name == "latest" else income_review.RevisedAccount
    columns = {code: i for i, code in enumerate(tape.codes)}
    days = {d: i for i, d in enumerate(tape.days)}
    restored = {(r["day"], r["code"]): r for r in tape.sources.get("restored", [])}
    checks, trials = Counter(), []
    rows = base["launches"]
    for row in rows:
        raw = quality_archive.proof_bytes(income_archive.folder(root, revised=True), row["proof"])
        original = json.loads(gzip.decompress(raw))[spec.PRIMARY]
        first, last = days[row["signal"]], days[row["end"]]
        inputs = original["base"]["selections"]
        accounts, books, counts = replay_one(tape, days, columns, inputs, first, last, account_type)
        check_control(books, original)
        checks.update(counts)
        checks.update(controls=len(CONTROLS), dualLimits=income_review.check_limits({spec.PRIMARY: books}, restored))
        if row["kind"] == "full":
            effect = quality_attribution.reconcile(books["cost1_day1"], books["cost1_day2"])
        proof = quality_archive.save_in(folder(root), books, check_only=check_only)
        trials.append(dict(proof=proof, source=row["proof"], accounts=accounts))
        del books, original
        if len(trials) == 1 or len(trials) % 12 == 0:
            LOG.info("%s %d 个账户，%d 份逐笔对照", name, checks["accounts"], checks["controls"])
    return dict(checks=dict(checks), trials=trials, attribution=effect, summary=summarize(name, rows, trials))


def run(root, *, check_only=False):
    first = income_archive.read(root)
    current = income_archive.read(root, first) if first else None
    if not current:
        raise ValueError("开盘压力复验缺少原始分红强度复核版")
    result = {}
    tape, _ = income_market.history(root)
    tape = income_review.history(root, tape)
    for name in spec.SPANS:
        if name == "latest":
            del tape
            tape, _ = income_market.latest(root)
            tape = income_notices.apply(tape)
        result[name] = part(root, tape, name, current["parts"][name], check_only=check_only)
    path = folder(root) / "report.json"
    if check_only:
        item = sealed.read(path, identity(current))
        if not item or item["result"] != result:
            raise ValueError("开盘时点联合压力重算有差异")
    else:
        item = sealed.publish(path, identity(current), datetime.now(archive.ZONE), result)
    LOG.info("时点压力核对完成 %s", item["digest"])
    for key, value in result.items():
        LOG.info("%s %s", key, value["checks"])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="月末目标不变，复验随后五个开盘与两档交易成本")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    logging.basicConfig(level=logging.INFO)
    run(args.root, check_only=args.verify)
