"""Re-match frozen daily targets with confirmed cash dividends. Never update the original study."""

import json
from argparse import ArgumentParser
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

from ..providers.tdx_package import TdxDailyPackageService
from ..snapshot_store import SnapshotStore
from . import cross_experiment_archive as archive
from . import (
    cross_managed,
    cross_mix_report,
    cross_position_ledger,
    cross_regime_report,
    research_rights,
)
from .cross_contributions import Recorder
from .cross_daily_execution import PARTICIPATION, DailyTape
from .cross_decay_recheck import ReviewTape, pending
from .cross_execution import ArchivedTape, needs
from .engine import SHANGHAI, money

PROTOCOL = "cash-replay-v1"
SIDES = ("strategy", "control")
ORDERS = ("orders", "controlOrders")


class LocalTape(DailyTape):
    """Load only the dated files already present. No providers or replacement fills."""

    def __init__(self, lab, days, codes, scope, cutoff):
        root = lab.path.parent
        super().__init__(root, days, {})
        self.review = ReviewTape(root, days, scope, lab.index_store, cutoff)
        self.terms = {}
        self.include_cash = False
        self.packages = {}
        for day in days:
            path = root / "paper-cross-daily-packages" / (day.replace("-", "") + ".zip")
            if not path.is_file():
                raise ValueError(f"{day} 缺少本地未复权日线包")
            content = path.read_bytes()
            rows = TdxDailyPackageService.parse(content, date.fromisoformat(day), a_shares_only=True)
            self.sessions[day] = {
                r.symbol.code: r for r in rows if r.symbol.code in codes and r.symbol.market.value in ("SH", "SZ")
            }
            self.packages[day] = archive.digest(
                [
                    [c, r.open, r.previous_close, r.close, r.volume, r.name]
                    for c, r in sorted(self.sessions[day].items())
                ]
            )

    def actions(self, code, day):
        if not self.include_cash:
            # This control is only accepted when all original NAVs, fills and fees reproduce.
            return []
        tape = self.review
        if code not in tape.rights:
            tape.rights[code] = tape.load(code)[1]
        events = tape.actions(code, day)
        claim = {"day": day}
        research_rights.merge(claim, events)
        if research_rights.incomplete(claim) or any(e["per_share_bonus"] for e in events):
            raise ValueError(f"{day} {code} 存在未核权益或非现金分配")
        if events:
            self.terms[f"{day}/{code}"] = events
        return events


def identity(info, study, phase, scope):
    execution = study["dailyExecution"]
    return {
        "protocol": PROTOCOL,
        "job": info["job"],
        "family": info["family"],
        "capital": info["capital"],
        "phase": phase,
        "source": archive.digest(
            [
                scope,
                execution["method"],
                execution["participation"],
                execution.get("unavailableDates"),
                execution[phase],
                study[phase],
                study["selection"]["sessions"],
            ]
        ),
    }


def location(root, key):
    return root / PROTOCOL / f"{archive.digest(key)}.json"


def load(root, info, study, phase, scope, cutoff):
    if not (root / PROTOCOL).is_dir() or not pending(study["dailyExecution"][phase]):
        return None
    key = identity(info, study, phase, scope)
    saved = archive.read(location(root, key), key)
    if not saved:
        return None
    stamp = datetime.fromisoformat(saved["createdAt"])
    if stamp.tzinfo is None or stamp > cutoff:
        raise ValueError("独立回放档案时间不符")
    return {"createdAt": saved["createdAt"], **saved["result"]["summary"]}


def changed_days(before, after, *, fills):
    def grouped(orders):
        result = defaultdict(list)
        for event in orders:
            if not fills:
                result[event["at"][:10]].append(event)
            elif event["action"] == "成交":
                result[event["at"][:10]].append(
                    tuple(event[k] for k in ("code", "side", "at", "quantity", "price", "fee"))
                )
        return result

    a, b = grouped(before), grouped(after)
    return sorted(day for day in a.keys() | b.keys() if a.get(day) != b.get(day))


def check_original(study, phase, tape):
    old = study["dailyExecution"][phase]
    original = cross_managed.replay_frozen(study, phase, tape, Recorder())
    if any(old[k] != original[k] for k in ("curve", "indexCurve", *ORDERS)):
        raise ValueError("未分红对照未复现原净值或委托，不能把差额归因于现金分红")
    for side in SIDES:
        if old[side] != {**original[side], "unresolvedActionDays": old[side]["unresolvedActionDays"]}:
            raise ValueError("未分红对照的持仓、成交或风险指标与原账不符")


def summarize(old, revised, ledgers):
    outcome = {"base": old["start"], "end": old["end"], "capital": old["capital"], "benchmark": old["benchmark"]}
    for side, key in zip(SIDES, ORDERS, strict=True):
        left, right = old[side], revised[side]
        income = [
            {"day": day, "code": code, "amount": amount}
            for day, point in ledgers[side].items()
            for code, amount in point["earnedCash"].items()
        ]
        delta = money((right["net"] - left["net"]) * old["capital"])
        outcome[side] = {
            "original": left["net"],
            "revised": right["net"],
            "delta": delta,
            "income": income,
            "other": money(delta - sum(r["amount"] for r in income)),
            "fills": [left["fills"], right["fills"]],
            "fees": [left["fees"], right["fees"]],
            "orderDays": changed_days(old[key], revised[key], fills=False),
            "fillDays": changed_days(old[key], revised[key], fills=True),
        }
    return outcome


def evaluate(lab, info, study, phase, scope, cutoff):
    execution = study["dailyExecution"]
    old, signals = execution[phase], study[phase]
    if (
        execution["method"] != "TDX_DAILY_OPEN_TARGET_V2"
        or execution["participation"] != PARTICIPATION
        or not pending(old)
        or not all(scope)
        or not scope[0] <= old["start"] < old["end"] <= scope[1]
        or old["end"] >= str(cutoff.date())
        or [p[0] for p in signals["curve"]] != [p[0] for p in old["curve"]]
        or any(old[k] != signals[k] for k in ("start", "end", "days"))
    ):
        raise ValueError("需要已结束、保留原目标且权益待核的全市场整手日线研究")
    candidate = {**old, **{s: {**old[s], "unresolvedActionDays": 0} for s in SIDES}}
    days, *_ = cross_regime_report.history({**execution, phase: candidate}, phase, info["capital"])
    tape = LocalTape(lab, days, needs(signals), scope, cutoff)
    check_original(study, phase, tape)
    tape.include_cash = True
    recorder = Recorder()
    revised = cross_managed.replay_frozen(study, phase, tape, recorder)
    _, _, events, *_ = cross_regime_report.history({**execution, phase: revised}, phase, info["capital"])
    if not tape.terms:
        raise ValueError("回放区间无可确认的现金分配")
    ledgers = {}
    for i, side in enumerate(SIDES):
        leg = revised[side]
        if leg["requested"] != leg["observedOpening"]:
            raise ValueError("未复权开盘价不全")
        points = cross_position_ledger.snapshot(recorder.points[i])
        view = {**revised, "strategy": leg, "curve": [[p[0], p[i + 1], p[i + 1]] for p in revised["curve"]]}
        cross_position_ledger.verify(view, events[i], points)
        ledgers[side] = points
    return {
        "summary": summarize(old, revised, ledgers),
        "execution": revised,
        "ledgers": ledgers,
        "dividends": tape.terms,
        "prices": tape.packages,
    }


def register(lab, job, phase):
    with ArchivedTape.read(lab.path) as db:
        db.execute("BEGIN")
        matches = list(cross_mix_report.catalog(db, job, None, "daily", pair_only=True))
        if len(matches) != 1 or matches[0][0]["job"] != job:
            raise ValueError("需要唯一的已完成全市场日线研究")
        info, study = matches[0]
        scope = db.execute(
            "SELECT request->>'$.researchStart',request->>'$.researchDate' FROM paper_job WHERE id=?", (job,)
        ).fetchone()
    cutoff = datetime.now(SHANGHAI)
    key = identity(info, study, phase, scope)
    path = location(lab.path.parent, key)
    result = evaluate(lab, info, study, phase, scope, cutoff)
    return archive.publish(path, key, cutoff, result)["result"]["summary"]


def main():
    parser = ArgumentParser(description="按冻结目标独立复验现金分红对整手成交的影响")
    parser.add_argument("jobs", type=int, nargs="+")
    parser.add_argument("--phase", choices=("development", "holdout"), default="development")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    args = parser.parse_args()
    lab = SimpleNamespace(
        path=args.data_dir / "paper-trading.db",
        index_store=SnapshotStore(args.data_dir / "market-data-snapshots.db", read_only=True),
    )
    for job in args.jobs:
        print(job, json.dumps(register(lab, job, args.phase), ensure_ascii=False))


if __name__ == "__main__":
    main()
