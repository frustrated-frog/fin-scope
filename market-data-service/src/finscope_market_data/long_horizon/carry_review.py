"""Annual attribution and mark-only liquidity stress for the two frozen continuous experiments."""
import argparse
from itertools import groupby
from pathlib import Path
from statistics import mean

from . import archive, continuous_market as market, continuous_report, continuous_study
from . import earnings_limits_notices as notices, earnings_study, factor_evidence, income_market
from . import participation_archive as store, payment_report, payment_source, payment_study
from . import protocol, risk_budget, statistics, verify

VERSION = "carry-review-v1"
KEY = dict(version=VERSION, continuous=continuous_report.SOURCE, reinvested=payment_report.SOURCE,
           haircut=risk_budget.HAIRCUT)


def inputs(root, policy):
    if policy == "continuous":
        directory, key = continuous_study.folder(root), continuous_study.KEY
    else:
        directory, key = payment_source.folder(root), payment_study.KEY
    item = store.read_file(directory / "report.json", key)
    if not item or item["digest"] != KEY[policy]:
        raise ValueError("逐年诊断的连续账户版本不符")
    raw = item["result"]
    books = {k: store.unpack(directory, raw["proofs"][k])["base"] for k in risk_budget.RULES}
    payments = {(d, c): pay for d, c, _, pay in raw.get("evidence", []) if pay}
    return raw, books, payments


def history(root, used, start):
    raw, refs = income_market.history(root)
    tape = earnings_study.prepare(root, raw, "middle")
    first = tape.days.index(start)
    left = market.subset(tape, first, used.intersection(tape.codes))
    return left, continuous_study.series(refs, first), market.closing(tape, -1)


def quotes(root, dates, refs, books):
    used = {e[k] for book in books.values() for e in book["orders"] for k in ("code", "target") if k in e}
    left, earlier, closing = history(root, used, dates[0])
    raw, latest = income_market.latest(root)
    tape = notices.apply(earnings_study.prepare(root, raw, "latest"), "whole")
    first = tape.days.index(left.days[-1])
    right = market.subset(tape, first, used.intersection(tape.codes))
    joined = market.references(earlier, continuous_study.series(latest, first))
    if {k: v.tolist() for k, v in joined.items()} != refs:
        raise ValueError("逐年诊断的参照价格发生变化")
    market.check_join(closing, market.closing(tape, first), {"base": books}, right.days[1])
    result = market.audit_tape(left, right, closing, joined)
    if list(result.days) != dates or set(result.codes) != used:
        raise ValueError("连续账户与估值行情不匹配")
    return result


def risk(rows, equity, frozen):
    # Retain positions, trades, cash and receivables. Reset the haircut on the next tradable close.
    def drawdown(fraction):
        return statistics.drawdown([v - fraction * f for v, f in zip(equity, frozen, strict=True)])

    ratios = [f / v for f, v in zip(frozen[1:], equity[1:], strict=True)]
    peak = max(ratios)
    return dict(drawdown=drawdown(0), haircutDrawdown=drawdown(risk_budget.HAIRCUT),
                zeroDrawdown=drawdown(1), peak=peak, peakDay=rows[ratios.index(peak)]["day"] if peak else None,
                staleDays=sum(bool(r.get("stale")) for r in rows), longGaps=sum(r.get("longGaps", 0) for r in rows))


def review(book, tape, payments):
    rows = book["curve"]
    equity, frozen = [verify.cents(book["capital"])], [0]
    streak = {}

    def mark(row, total, missing):
        nonlocal streak
        streak = {k: streak.get(k, 0) + 1 for k in missing}
        amount = sum(missing.values())
        if (len(missing) != row.get("stale", 0) or sum(n >= 20 for n in streak.values()) != row.get("longGaps", 0)
                or not 0 <= amount <= total):
            raise ValueError("持仓缺价笔数、连续天数或估值不符")
        equity.append(total)
        frozen.append(amount)

    if len(rows) + 1 != len(tape.days) or book["capital"] != protocol.CAPITAL:
        raise ValueError("逐年诊断仅适用完整标准账户")
    verify.account(book, tape, 0, paydays=payments, on_mark=mark)
    years = []
    start = 0
    for _, group in groupby(rows, key=lambda r: r["day"][:4]):
        period = list(group)
        end = start + len(period)
        opening = equity[start] / 100
        pnl = factor_evidence.attribution(dict(curve=period, capital=opening,
                                               contributions=book["contributions"][start:end]))
        years.append(dict(start=period[0]["day"], end=period[-1]["day"], opening=opening,
                          closing=equity[end] / 100, exposure=mean(r["exposure"] for r in period),
                          costs=sum(verify.cents(r.get(k, 0)) for r in period for k in ("fees", "slippage")) / 100,
                          **risk(period, equity[start:end+1], frozen[start:end+1]), **pnl))
        start = end
    return dict(years=years, **risk(rows, equity, frozen))


def run(root, *, check_only=False):
    base, original, _ = inputs(root, "continuous")
    paid, revised, payments = inputs(root, "reinvested")
    if paid["dates"] != base["dates"] or paid["refs"] != base["refs"]:
        raise ValueError("两种派息口径的日期或参照不一致")
    books = {**original, **{"paid-" + k: v for k, v in revised.items()}}
    tape = quotes(root, base["dates"], base["refs"], books)
    result = dict(continuous={k: review(b, tape, {}) for k, b in original.items()},
                  reinvested={k: review(b, tape, payments) for k, b in revised.items()})
    item = store.finish(root / archive.FOLDER / VERSION / "summary.json", KEY, result, check_only)
    print(item["digest"], len(books), "个标准账户")
    return item


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="连续账户逐年归因与缺价估值压力")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.root, check_only=args.verify)
