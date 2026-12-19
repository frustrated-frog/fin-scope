"""Offline verification of older research from archived fills, rights and unadjusted closes.

No order generation, network requests or updates of either paper database.
"""

import json
from argparse import ArgumentParser
from collections import defaultdict
from datetime import date
from pathlib import Path

from ..providers.tdx_package import TdxDailyPackageService
from . import cross_position_ledger as ledger
from . import research_rights
from .alpha_daily import save
from .cross_enrollment import finite
from .cross_execution import ArchivedTape
from .cross_regime_report import history
from .cross_trial_tape import TrialDailyTape
from .engine import money, new_book


def distributions(tape, book, holdings, day):
    income = {}
    for code, quantity in holdings.items():
        if code not in tape.rights:
            tape.rights[code] = tape.load(code, include_prices=False)[1]
        claim = {"day": day, "shares": quantity, "code": code}
        research_rights.merge(claim, tape.actions(code, day))
        if research_rights.incomplete(claim):
            raise ValueError(f"{day} 缺少可核实的公司权益")
        if not claim["events"]:
            continue
        if any(event["per_share_bonus"] for event in claim["events"]):
            raise ValueError("旧档没有送转股入账记录，无法仅凭委托核对股数")
        book["entitlements"][day + "/" + code] = claim
        income[code] = money(sum(research_rights.cash_amount(claim, event) for event in claim["events"]))
    research_rights.apply(book, day)
    return income


def rebuild(sample, events, tape, prices, *, exact_equity=False):
    book = new_book(sample["capital"])
    book["entitlements"] = {}
    marks, holdings = {}, {}
    for (day, level, _), orders in zip(sample["curve"], [[], *events], strict=True):
        income = distributions(tape, book, holdings, day)
        holdings, flow = ledger.roll(holdings, orders)
        book["cash"] = money(book["cash"] + flow)
        suspended = sample.get("suspensions", {}).get(day, {})
        raw = prices.get(day, {}) if any(code not in suspended for code in holdings) else {}
        values = {}
        for code, n in holdings.items():
            price = suspended.get(code, raw.get(code))
            if not finite(price) or price <= 0:
                raise ValueError(f"{day} 缺少未复权收盘价")
            values[code] = money(price * n)
        marks[day] = {
            "holdings": holdings,
            "cash": book["cash"],
            "positionValues": values,
            "receivable": book.get("dividendReceivable", 0.0),
            "earnedCash": income,
        }
        if exact_equity:
            equity = money(book["cash"] + marks[day]["receivable"] + sum(values.values()))
            delta = money(equity - money(level * sample["capital"]))
            if delta:
                receipts = "、".join(f"{code} {value:.2f} 元" for code, value in sorted(income.items()))
                note = f"（当日分红 {receipts}）" if receipts else ""
                raise ValueError(f"{day} 复核权益较原账 {delta:+.2f} 元{note}")
    ledger.verify(sample, events, marks)
    return marks


def quotes(root, batches):
    needed = defaultdict(set)
    for _, _, sample, events in batches:
        holdings = {}
        for (day, _, _), orders in zip(sample["curve"][1:], events, strict=True):
            holdings, _ = ledger.roll(holdings, orders)
            needed[day].update(holdings)
    prices = {}
    for day, codes in sorted(needed.items()):
        path = root / "paper-cross-daily-packages" / (day.replace("-", "") + ".zip")
        if not codes or not path.is_file():
            continue
        rows = TdxDailyPackageService.parse(path.read_bytes(), date.fromisoformat(day), a_shares_only=True)
        prices[day] = {
            r.symbol.code: r.close
            for r in rows
            if r.symbol.code in codes and r.volume > 0 and r.symbol.market.value in ("SH", "SZ")
        }
    return prices


def prepare(root, before):
    pending = []
    counts = {"blocked": 0, "verified": 0, "created": 0}
    with ArchivedTape.read(root / "paper-trading.db") as db:
        rows = db.execute(
            """
            SELECT j.id,j.request,w.result FROM paper_job j JOIN paper_walk_result w ON w.job=j.id
            WHERE j.id<? AND j.state='DONE' AND json_type(j.request,'$.personalStudy') IS NULL
              AND j.request->>'$.direction.pool'='MARKET_DAILY' AND j.request->>'$.portfolioAware'=1
            ORDER BY j.id DESC LIMIT 100
        """,
            (before,),
        )
        for job, raw, data in rows:
            request = json.loads(raw)
            for family, study in json.loads(data)["studies"].items():
                if not study.get("portfolioAware"):
                    continue
                execution = study.get("dailyExecution") or study["execution"]
                for phase in ("development", "holdout"):
                    try:
                        _, _, events, _, _ = history(execution, phase, request["capital"])
                    except ValueError:
                        counts["blocked"] += 1
                        continue
                    sample = execution[phase]
                    path = ledger.archive_path(root, job, family, phase, sample)
                    if "positionLedger" in sample or path.exists():
                        ledger.read(root, job, family, phase, sample, events[0])
                        counts["verified"] += 1
                    else:
                        pending.append((path, request, sample, events[0]))
    return pending, counts


def supplement(root, before):
    pending, counts = prepare(root, before)
    prices = quotes(root, pending)
    for path, request, sample, events in pending:
        days = [row[0] for row in sample["curve"]]
        # No requested symbols and fill=False keep both quote and action providers offline.
        tape = TrialDailyTape(root, days, {}, request["researchStart"], request["researchDate"], False)
        marks = rebuild(sample, events, tape, prices)
        path.parent.mkdir(parents=True, exist_ok=True)
        save(path, marks)
        counts["created"] += 1
    return counts


if __name__ == "__main__":
    parser = ArgumentParser(description="只用本地资料复核旧研究收盘持仓，按编号倒序每批最多 100 份")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--before", type=int, default=2**63 - 1)
    args = parser.parse_args()
    print(supplement(args.data_dir, args.before))
