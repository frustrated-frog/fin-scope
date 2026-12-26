"""Diagnostic valuations only. Never trade, redistribute, or spend marked-down inventory."""
import argparse
from datetime import datetime
import gzip
import json
from math import isclose
from pathlib import Path

from ..paper import cross_experiment_archive as sealed
from . import archive, income_archive, income_market, income_notices, income_protocol as spec, income_review
from . import quality_archive, statistics, verify

SCENARIOS = ("book", "discount", "zero")


def path(root):
    return income_archive.folder(root, revised=True) / "stale-valuation.json"


def identity(study):
    return dict(version="stale-valuation-v1", study=study["digest"], plan="34bae7b9")


def worst(dates, nav):
    """Earliest trough and the last corresponding high, including the cash opening."""
    peak = high = bottom = 0
    drawdown = 0.
    for i, amount in enumerate(nav):
        if amount >= nav[high]:
            high = i
        depth = amount / nav[high] - 1
        if depth < drawdown:
            peak, bottom, drawdown = high, i, depth
    recovery = next((dates[j] for j in range(bottom + 1, len(nav)) if nav[j] >= nav[peak]), None)
    return dict(net=statistics.change(nav, 0, -1), drawdown=drawdown, peak=dates[peak], trough=dates[bottom],
                recovery=recovery if drawdown else dates[0])


def value_book(book, tape, start):
    capital = verify.cents(book["capital"])
    dates, values, blocked = [tape.days[start]], [capital], [0]
    streaks, duration, long_days = {}, 0, 0
    high, concentration, end = 0, {}, {}

    def observe(row, equity, held):
        nonlocal streaks, duration, long_days, high, concentration, end
        streaks = {k: streaks.get(k, 0) + 1 for k in held}
        long_count = sum(d >= 20 for d in streaks.values())
        if len(held) != row.get("stale", 0) or long_count != row.get("longGaps", 0):
            raise ValueError("逐股无成交计数与账户日账不一致")
        duration = max(duration, max(streaks.values(), default=0))
        long_days += int(long_count > 0)
        locked = sum(held.values())
        if locked < 0 or locked > equity:
            raise ValueError("无成交持仓估值越界")
        values.append(equity)
        dates.append(row["day"])
        blocked.append(locked)
        if locked * values[high] > blocked[high] * equity:
            high, concentration = len(values) - 1, held
        end = held

    verify.account(book, tape, start, on_mark=observe)
    paths = dict(book=values, discount=[v - (w+2)//5 for v, w in zip(values, blocked, strict=True)],
                 zero=[v - w for v, w in zip(values, blocked, strict=True)])
    return dict(days=len(values)-1, staleDays=sum(v > 0 for v in blocked), longDays=long_days, duration=duration,
                maxShare=blocked[high] / values[high], maxDay=dates[high] if high else None,
                maxCount=len(concentration), maxValue=blocked[high]/100, endCount=len(end),
                endShare=blocked[-1]/values[-1], endValue=blocked[-1]/100,
                scenarios={k: worst(dates, nav) for k, nav in paths.items()})


def summary(results, rows, fund):
    if len(results) != len(rows) or len(rows) < 2:
        raise ValueError("无成交压力账户缺失")
    rolling = results[1:]
    counts = dict(count=len(rolling), stale=sum(r["staleDays"] > 0 for r in rolling),
                  ending=sum(r["endCount"] > 0 for r in rolling))
    for key in SCENARIOS:
        cuts = [r["scenarios"][key] for r in rolling]
        counts[key] = dict(losses=sum(c["net"] < 0 for c in cuts), minimum=min(c["net"] for c in cuts),
                           worstDrawdown=min(c["drawdown"] for c in cuts),
                           wins={ref: sum(c["net"] > r["references"][ref] for c, r in zip(cuts, rows[1:], strict=True))
                                 for ref in ("510300", fund)})
    return dict(full=results[0], rolling=counts, days=sum(r["days"] for r in results))


def process(root, name, part, tape):
    rows = part["launches"]
    checks = {rule: [] for rule in spec.RULES}
    for row in rows:
        raw = quality_archive.proof_bytes(income_archive.folder(root, revised=True), row["proof"])
        group = json.loads(gzip.decompress(raw))
        start = tape.days.index(row["signal"])
        for key in spec.RULES:
            diagnostic = value_book(group[key]["base"], tape, start)
            base = row["accounts"][key]["base"]
            if (diagnostic["days"] != row["days"] or
                    not all(isclose(base[k], diagnostic["scenarios"]["book"][k], abs_tol=1e-10)
                            for k in ("net", "drawdown"))):
                raise ValueError("原估值未能复现派现账户的收益和回撤")
            checks[key].append(diagnostic)
        del group
    return {k: summary(v, rows, spec.SPANS[name][2]) for k, v in checks.items()}


def run(root, *, check_only=False):
    first = income_archive.read(root)
    current = income_archive.read(root, first) if first else None
    if not current:
        raise ValueError("需先完成派现强度权益复核")
    tape, _ = income_market.history(root)
    tape = income_review.history(root, tape)
    result = {}
    for name in spec.SPANS:
        part = current["parts"][name]
        if name == "latest":
            del tape
            tape, _ = income_market.latest(root)
            tape = income_notices.apply(tape)
        if sealed.digest(tape.sources) != part["sourceDigest"]:
            raise ValueError("估值诊断与原市场来源不一致")
        result[name] = process(root, name, part, tape)
        print(name, sum(v["days"] for v in result[name].values()), flush=True)
    if check_only:
        item = sealed.read(path(root), identity(current))
        if not item or item["result"] != result:
            raise ValueError("无成交压力诊断重算有差异")
    else:
        item = sealed.publish(path(root), identity(current), datetime.now(archive.ZONE), result)
    print(item["digest"])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="复核所有基准成本账户无成交持仓暴露、期末估值及回撤")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.root, check_only=args.verify)
