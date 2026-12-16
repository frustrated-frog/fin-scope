"""One cash book per profile. Blend only settled personal main accounts' fresh plans."""
import json
from copy import deepcopy
from datetime import date, datetime, time, timedelta
from math import isfinite
from types import SimpleNamespace

from ..forecast.trading_calendar import next_session, previous_session
from ..providers.base import ProviderError
from ..providers.tdx_package import TdxDailyPackageService
from ..risk_factors import BENCHMARK
from . import alpha_forward_prices, cross_live, cross_targets, forward_attribution, personal_feedback, personal_profile, research_rights
from .engine import SHANGHAI, money, new_book, one_lot_cost
from .personal_profile import Profile

KIND = "PERSONAL_PORTFOLIO"


def configure(lab, revision, members, now):
    if not members or len(members) != len(set(members)) or len(members) > 20:
        raise ValueError("请选择 1 至 20 个不同的个人主策略")
    with lab.db() as db:
        db.execute("BEGIN IMMEDIATE")
        profile = personal_profile.require(db, revision)
        lab.jobs.schema(db)
        allowed = {row[0] for row in db.execute("""SELECT a.id FROM paper_account a
            JOIN paper_simulation_tier t ON t.version=a.id WHERE t.control=0 AND a.lifecycle='RUNNING'
            AND json_type(a.book,'$.costTrial') IS NULL AND json_extract(a.book,'$.profileRevision')=?""", (revision,))}
        if not set(members) <= allowed:
            raise ValueError("组合仅可采用当前画像下运行中的个人主策略")
        fingerprint = f"personal-portfolio:{revision}"
        row = db.execute("""SELECT id,book FROM paper_account JOIN paper_version USING(id)
                            WHERE fingerprint=?""", (fingerprint,)).fetchone()
        current = json.loads(row["book"])["members"] if row else []
        additions = set(members) - set(current)
        if additions:
            reports = personal_feedback.reviews(db, revision, lab.index_store, now)
            if any(r["excluded"] and r["id"] in additions for r in reports):
                raise ValueError("已淘汰的个人策略暂不能新增到组合，原有成员和冻结计划不变")
        if row:
            if current != sorted(members):
                db.execute("""UPDATE paper_account SET book=json_set(book,'$.members',json(?)),revision=revision+1
                              WHERE id=?""", (json.dumps(sorted(members)), row["id"]))
            return row["id"]
        spec = {"capital": profile.capital, "rule": {"kind": KIND, "crossCadence": "DAILY"}}
        account = db.execute("""INSERT INTO paper_version(fingerprint,spec,history,created)
                                VALUES(?,?,?,?)""", (fingerprint, json.dumps(spec),
                                 json.dumps({"crossResearch": {"validation": {"mechanism": KIND}}}), now.isoformat())).lastrowid
        book = new_book(profile.capital)
        book.update(profileRevision=revision, personalProfile=profile.model_dump(), members=sorted(members),
                    crossTargets={})
        db.execute("INSERT INTO paper_account(id,started,book,status) VALUES(?,?,?,?)",
                   (account, now.isoformat(), json.dumps(book), "等待各主策略的同日计划"))
        return account


def blend(book, sources, day, target, published):
    """Keep idle budgets in cash. Missing input is never interpreted as an instruction to liquidate."""
    profile = Profile.model_validate(book["personalProfile"])
    members = book["members"]
    weights, evidence, buyable = {}, [], set()
    deadline = datetime.combine(target, time(9, 30), SHANGHAI)
    if published >= deadline:
        return "已错过冻结时间，等待下次决策"
    for member in members:
        source = sources.get(member, {})
        plan = source.get("crossPlan", {})
        if (source.get("costTrial") or source.get("profileRevision") != book["profileRevision"]
                or not source.get("personalProfile")
                or not profile.same_terms(Profile.model_validate(source["personalProfile"]))
                or plan.get("asOf") != day or plan.get("day") != str(target) or plan.get("consumed")
                or not plan.get("targetExecution") or plan.get("retryAttempt") or plan.get("remaining") is not None
                or not plan.get("frozen") or datetime.fromisoformat(plan["frozen"]) > published
                or source.get("stale") or research_rights.unresolved(source)):
            return f"等待个人主策略 P{member} 同日有效计划，保持现有持仓"
        targets = source.get("crossTargets")
        if targets is None or any(not isfinite(w) or not 0 < w <= profile.maxWeight + 1e-10 for w in targets.values()) or sum(targets.values()) > 1 + 1e-10:
            raise ValueError("个人主策略权重无效")
        profile.check(targets)
        evidence.append({"id": member, "frozen": plan["frozen"], "weights": targets})
        for code, value in targets.items():
            weights[code] = weights.get(code, 0.) + value / len(members)
            if code not in source.get("crossReduceOnly", ()):
                buyable.add(code)
    reduce_only = weights.keys() - buyable
    for code in reduce_only:
        pos = book["positions"].get(code)
        if not pos:
            del weights[code]
        else:
            value = pos["price"] * sum(q for _, q in pos["lots"])
            weights[code] = min(weights[code], value / book["equity"])
    book["crossReduceOnly"] = sorted(weights.keys() - buyable)
    book["crossAllocation"] = {"method": KIND, "maxWeight": profile.maxWeight}
    cross_live.freeze_weights(book, weights, day, target, published)
    book["crossPlan"]["members"] = evidence
    return "同一笔本金等额分配，已冻结下一交易日目标"


def evening(lab, rows, stamp, *, refreshed=None):
    sources, portfolios = [], []
    for row in rows:
        if json.loads(row["spec"])["rule"]["kind"] == KIND:
            portfolios.append(row)
        else:
            sources.append(row)
    if sources:
        cross_live.evening(lab, sources, stamp, refreshed=refreshed)
    if not portfolios:
        return
    day = previous_session(stamp.date() + timedelta(days=int(stamp.hour >= 17)))
    target = next_session(day) if day else None
    if not target or stamp >= datetime.combine(target, time(9, 30), SHANGHAI):
        return
    as_of = str(day)
    close = datetime.combine(day, time(15), SHANGHAI)
    books = {row["id"]: json.loads(row["book"]) for row in cross_live.accounts(lab)}
    for row in portfolios:
        book = (refreshed or {}).get(row["id"]) or json.loads(row["book"])
        previous = book.get("crossPlan", {})
        if previous.get("asOf") == as_of and previous.get("members"):
            continue
        point = None
        missed = cross_live.expire_weight_plan(book, as_of, target, stamp)
        # A missed or partial blend must not be rolled over without the members' current authorizations.
        if book.get("crossPlan", {}).get("retryAttempt"):
            book["crossPlan"]["consumed"] = True
            if missed:
                book["lastMissedTargetPlan"]["retried"] = None
        capital = book["personalProfile"]["capital"]
        recent = lab.index_store.daily_history_as_of(BENCHMARK, as_of, 1)
        benchmark = next((b.close for b in recent if b.trade_date == as_of and b.is_complete and b.close > 0), None)
        if benchmark:
            book.setdefault("crossIndexBase", benchmark)
        if row["started"] < close.isoformat() and book.get("crossMarkDay") != as_of:
            raw = alpha_forward_prices.equity_closes(lab.path.parent, as_of)
            suspended = cross_live.prospective_suspensions(lab, row["id"], book, raw, day, {})
            marks = raw | {c: SimpleNamespace(close=item["close"]) for c, item in suspended.items()}
            point = cross_live.settle(book, marks, close, capital, benchmark)
            forward_attribution.record_marks(book, point)
            if suspended:
                point["suspensions"] = suspended
            point["events"].extend(missed)
            point["sources"] = previous.get("members", [])
        if book.get("stale") or research_rights.unresolved(book) or not benchmark:
            status = "估值、权益或基准不完整，暂不生成新计划"
        else:
            status = blend(book, books, as_of, target, cross_live.now())
        cross_live.write(lab, row, book, status, point)


def preview(root, book):
    """Read only the decision day's cached close. Never fetch on a desk read or write a fill."""
    plan = book.get("crossPlan")
    if not plan or plan.get("consumed") or not plan.get("members"):
        return None
    if book.get("stale") or research_rights.unresolved(book):
        return {"reason": "持仓估值或权益未核实"}
    day = date.fromisoformat(plan["asOf"])
    path = root / "alpha-equity-packages" / (day.strftime("%Y%m%d") + ".zip")
    try:
        if path.is_symlink() or path.stat().st_size > TdxDailyPackageService.max_download_bytes:
            return {"reason": "本地盘后包无效"}
        records = TdxDailyPackageService.parse(path.read_bytes(), day, a_shares_only=True)
    except (ValueError, ProviderError, OSError):
        return {"reason": "缺少有效的决策日盘后包"}
    codes = book["crossTargets"].keys() | book["positions"].keys()
    prices = {r.symbol.code: r.close for r in records if r.symbol.code in codes
              and r.volume > 0 and r.amount > 0 and isfinite(r.close) and r.close > 0}
    return estimate(book, prices)


def estimate(book, prices):
    """Whole-lot scenario assuming a flat opening, no trading halt and sufficient volume."""
    weights = book["crossTargets"]
    codes = weights.keys() | book["positions"].keys()
    if codes - prices.keys():
        return {"reason": "缺少未复权收盘价 " + "、".join(sorted(codes - prices.keys()))}
    scratch = deepcopy(book)
    plan = book["crossPlan"]
    stamp = datetime.combine(date.fromisoformat(plan["day"]), time(9, 30), SHANGHAI)
    trades, _ = cross_targets.trade(
        scratch, weights, prices, stamp, quote=float, capacity=lambda _: (10**10, ""),
        reject=lambda *_: None)
    events = {e["code"]: e for e in trades}
    rows = {}
    for code in sorted(codes):
        qty = sum(q for _, q in scratch["positions"].get(code, {}).get("lots", []))
        event = events.get(code, {})
        lot = money(one_lot_cost(code, prices[code]))
        budget = money(book["equity"] * weights.get(code, 0))
        reason = None
        if event.get("quantityRemaining"):
            reason = event["reason"]
        elif weights.get(code) and not qty:
            reason = "仅允许减仓" if code in book.get("crossReduceOnly", ()) else (
                "一手超过目标金额，取整后为零" if lot > budget else "可用预算不足，取整后为零")
        rows[code] = {"price": prices[code], "oneLot": lot, "budget": budget, "shares": qty, "reason": reason}
    return {"rows": rows, "cash": scratch["cash"], "fees": money(scratch["fees"] - book["fees"]),
            "covered": sum(bool(rows[c]["shares"]) for c in weights)}
