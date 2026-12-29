"""Evidence from settled private books only. Assess a pair separately from its portfolio."""
import json
from datetime import date, timedelta
from enum import StrEnum
from math import isfinite

from ..forecast.trading_calendar import consecutive_observed_sessions, previous_session
from . import forward_attribution, performance_ledger, personal_cost_report, personal_costs, personal_rights
from .engine import money

BLOCK = 10
WINDOW = BLOCK * 2


class Verdict(StrEnum):
    COST = "COST"
    WATCH = "WATCH"
    LEADING = "LEADING"
    EXCLUDED = "EXCLUDED"
    INCOMPLETE = "INCOMPLETE"
    PORTFOLIO = "PORTFOLIO"


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS personal_review(
        account INTEGER NOT NULL, day TEXT NOT NULL, revision INTEGER NOT NULL,
        verdict TEXT NOT NULL, evidence TEXT NOT NULL, recorded TEXT NOT NULL,
        PRIMARY KEY(account,day))""")


def cutoff(now):
    day = previous_session(now.date() + timedelta(days=int(now.hour >= 15)))
    return day.isoformat() if day else None


def ledger(db, account, through, *, experiment=False):
    """Read up to twenty full sessions and one opening mark, ignoring subsequent intraday activity."""
    end = through + "T15:00:00+08:00"
    marks = db.execute("""SELECT at FROM paper_point WHERE id=? AND at<=?
        AND substr(at,12,5)='15:00' ORDER BY at DESC LIMIT ?""", (account, end, WINDOW + 1)).fetchall()
    if not marks:
        return [], []
    start = marks[-1][0][:10]
    points = [json.loads(row[0]) for row in db.execute("""SELECT json_remove(point,'$.signalEvidence')
        FROM paper_point WHERE id=? AND at>=? AND at<=? ORDER BY at""", (account, start, marks[0][0]))]
    personal_rights.reconcile(db, account, points)
    closes = [p for p in points if p["at"][11:16] == "15:00"]
    # Never use an old intraday point with no matching settlement.
    if {p["at"][:10] for p in points} != {p["at"][:10] for p in closes}:
        raise ValueError("成交日缺少对应收盘")
    if experiment:
        personal_cost_report.mark_repeats(points)
    if len(closes) > WINDOW:
        points = [p for p in points if p["at"] > closes[0]["at"]]
    return closes, points


def portfolio_marks(db, account, closes):
    """The first combined books saved holdings but omitted security values in the close point."""
    recovered = {}
    for close in closes:
        if "positionValues" in close:
            continue
        day = close["at"][:10]
        saved = db.execute("""SELECT json_extract(evidence,'$.recoveredMarks') FROM personal_review
            WHERE account=? AND day=?""", (account, day)).fetchone()
        if saved and saved[0]:
            close.update(json.loads(saved[0]))
            continue
        row = db.execute("SELECT book FROM paper_account WHERE id=? AND json_extract(book,'$.last')=?",
                         (account, close["at"])).fetchone()
        if not row:
            continue
        book = json.loads(row[0])
        positions = book["positions"]
        if (any(p.get("pricedAt") != close["at"] for p in positions.values())
                or {c: sum(q for _, q in p["lots"]) for c, p in positions.items()} != close["holdings"]):
            continue
        forward_attribution.record_marks(book, close)
        if close is closes[-1]:
            recovered = dict(positionValues=close["positionValues"], receivable=close["receivable"])
    return recovered


def valid_close(p):
    marks = p.get("positionValues")
    return (not p.get("stale") and not p.get("unresolvedActions") and marks is not None
            and p.get("holdings", {}).keys() == marks.keys()
            and isfinite(p["equity"]) and p["equity"] > 0
            and abs(p["equity"] - p["cash"] - p.get("receivable", 0) - sum(marks.values())) <= .02)


def metrics(closes, points, capital, *, experiment=False):
    prior = closes[0] if len(closes) > WINDOW else None
    days = closes[-WINDOW:]
    opening = prior["equity"] if prior else capital
    net = money(days[-1]["equity"] - opening)
    events = [e for p in points for e in p["events"]]
    fills = [e for e in events if e["action"] == "成交"]
    if not all(forward_attribution.has_execution_terms(e) and e.get("fee") is not None for e in fills):
        raise ValueError("成交明细不完整")
    fees = money(sum(e["fee"] for e in fills))
    amount = money(sum(money(e["quantity"] * e["price"]) for e in fills))
    bridge = forward_attribution.summarize(points, prior, capital, net, fees)
    if bridge["stocks"] is None:
        raise ValueError("持仓估值无法核对")
    losers = sorted((s for s in bridge["stocks"] if s["net"] < 0), key=lambda s: (s["net"], s["code"]))
    high, drawdown = opening, 0.
    for close in days:
        high = max(high, close["equity"])
        drawdown = max(drawdown, 1 - close["equity"] / high)
    opens = [p for p in points if p["at"][11:16] == "09:35"]
    switches = sum({"BUY", "SELL"} <= {e.get("side") for e in p["events"] if e["action"] == "成交"}
                   for p in opens)
    coverage = [p["targetDeviation"] for p in opens if p.get("targetDeviation")]
    extra = {}
    if experiment:
        extra = {"exposure": sum(sum(d["positionValues"].values()) / d["equity"] for d in days) / len(days),
                 "deviation": sum(d["deviation"] for d in coverage) / len(coverage) if coverage else None,
                 "stocks": bridge["stocks"]}
    return dict(**extra, opening=opening, equity=days[-1]["equity"], net=net / opening, pnl=net,
                costs=personal_costs.forward(points, days, fees),
                confirmedEmpty={k: v for p in days for k, v in p.get("confirmedEmpty", {}).items()},
                drawdown=drawdown, fills=len(fills), fees=fees, amount=amount, turnover=amount/opening, switchDays=switches,
                minimumFees=sum(personal_costs.minimum(e) for e in fills),
                unfilled=sum(e.get("fillStatus") in ("UNFILLED", "PARTIAL") for e in events),
                targets=sum(d["targetCount"] for d in coverage),
                missed=sum(d["targetCount"] - d["targetHeld"] for d in coverage),
                zeroLots=sum(len(p["zeroLots"]) for p in opens) if all("zeroLots" in p for p in opens) else None,
                losers=losers[:3], lossCount=len(losers), residual=bridge["residual"],
                receivable=bridge["receivableChange"])


def blocks(main, control, levels, base, capital):
    result = []
    days = main[-WINDOW:]
    for start in range(0, len(days), BLOCK):
        end = min(start + BLOCK, len(days))
        before = days[start - 1]["at"][:10] if start else base
        last = days[end - 1]["at"][:10]

        def change(rows):
            offset = len(rows) - len(days)
            initial = rows[offset + start - 1]["equity"] if offset + start else capital
            return rows[offset + end - 1]["equity"] / initial - 1

        different = sum(p["holdings"] != q["holdings"] for p, q in
                        zip(days[start:end], control[-WINDOW:][start:end])) if control else None
        result.append(dict(start=days[start]["at"][:10], end=last, days=end-start, net=change(main),
                           control=change(control) if control else None, different=different,
                           benchmark=levels[last]/levels[before]-1 if levels.get(before) and levels.get(last) else None))
    return result


def decide(parts):
    if sum(p["days"] for p in parts) < WINDOW:
        return Verdict.WATCH, "等待满 20 个共同收盘日"
    if not all(p["different"] for p in parts):
        return Verdict.WATCH, "至少一段的每日收盘持仓均与对照相同"
    if all(p["net"] < min(0., p["control"], p["benchmark"]) for p in parts):
        return Verdict.EXCLUDED, "两段均亏损且同时落后对照和沪深 300"
    if all(p["net"] > max(0., p["control"], p["benchmark"]) for p in parts):
        return Verdict.LEADING, "两段均盈利且同时领先对照和沪深 300"
    return Verdict.WATCH, "两段结果未形成一致判定"


def analyze(db, store, row, through, cache):
    experiment = row["costParent"] is not None
    if row["job"] and not row["peer"]:
        raise ValueError("缺少相同画像的配对账户")
    main, points = ledger(db, row["id"], through, experiment=experiment)
    if not main:
        if experiment and row["firstDay"] <= through:
            raise ValueError("等待首次共同收盘结算")
        return {"days": 0, "verdict": Verdict.COST if experiment else Verdict.WATCH, "reason": "等待首次收盘"}
    dates = [p["at"][:10] for p in main]
    if dates[-1] != through:
        raise ValueError("等待最新交易日结算")
    if not all(consecutive_observed_sessions(date.fromisoformat(a), date.fromisoformat(b))
               for a, b in zip(dates, dates[1:])):
        raise ValueError("收盘日不连续")
    control, other = ledger(db, row["peer"], through) if row["peer"] else ([], [])
    if row["peer"] and dates != [p["at"][:10] for p in control]:
        raise ValueError("主策略与对照的结算日期不一致")
    recovered = portfolio_marks(db, row["id"], main) if not row["job"] else None
    if not all(valid_close(p) for p in main + control):
        raise ValueError("持仓估值或权益不完整")
    first = dates[-WINDOW:][0]
    if experiment:
        if len(main) <= WINDOW and first != row["firstDay"]:
            raise ValueError("缺少开户后的首个交易日")
        if any(p.get("trialGap") for p in main[-WINDOW:] + control[-WINDOW:]):
            raise ValueError("窗口中有缺少同日决策或错过开盘的交易日")
        if any(p.get("stale") or p.get("unpricedTargets") for p in points + other):
            raise ValueError("开盘报价不全，暂不比较执行差异")
    prior = previous_session(date.fromisoformat(first))
    if not prior or (len(main) <= WINDOW and any(not str(prior) <= started[:10] <= first
                       for started in (row["started"], row["peerStarted"]) if started)):
        raise ValueError("缺少可核对的期初估值")
    base = str(prior)
    span = [base, *dates[-WINDOW:]]
    if tuple(span) not in cache:
        cache[tuple(span)] = performance_ledger.benchmark_levels(store, span, 100000.)
    levels = cache[tuple(span)]
    capital = row["capital"]
    parts = blocks(main, control, levels, base, capital)
    if not all(levels.get(day) for day in span):
        raise ValueError("沪深 300 缺少完整的同期收盘")
    result = dict(days=len(span)-1, start=first, end=through, benchmark=levels[through]/levels[base]-1,
                  main=metrics(main, points, capital, experiment=experiment), blocks=parts)
    if control:
        result["control"] = metrics(control, other, capital, experiment=experiment)
        if experiment:
            result["experiment"] = personal_cost_report.compare(
                result, main[-WINDOW:], control[-WINDOW:], points, other, levels, base)
            verdict, reason = Verdict.COST, personal_cost_report.interpretation(result, WINDOW)
        else:
            verdict, reason = decide(parts)
    else:
        verdict, reason = Verdict.PORTFOLIO, "统一组合独立计账，不参与策略筛选"
    if recovered:
        result["recoveredMarks"] = recovered
    return dict(result, verdict=verdict, reason=reason)


def latest(db, revision, through):
    records = db.execute("""SELECT r.account,r.day,r.verdict FROM personal_review r JOIN (
        SELECT account,max(day) day FROM personal_review WHERE revision=? AND day<=?
        AND verdict IN (?,?) GROUP BY account) USING(account,day)""",
        (revision, through, Verdict.EXCLUDED, Verdict.LEADING))
    return {account: (day, verdict) for account, day, verdict in records}


def reviews(db, revision, store, now, *, accounts=None):
    through = cutoff(now)
    rows = db.execute("""SELECT a.id,a.started,t.job,c.id peer,c.started peerStarted,
        json_extract(a.book,'$.personalProfile.capital') capital,
        json_extract(a.book,'$.costTrial.parent') costParent,
        json_extract(a.book,'$.costTrial.firstDay') firstDay,
        json_extract(j.request,'$.programs[0].name') name
        FROM paper_account a LEFT JOIN paper_simulation_tier t ON a.id=t.version
        LEFT JOIN paper_job j ON j.id=t.job
        LEFT JOIN paper_simulation_tier pair ON pair.job=t.job AND pair.control=1 AND pair.family=t.family
        LEFT JOIN paper_account c ON c.id=pair.version AND c.lifecycle='RUNNING'
            AND json_extract(c.book,'$.profileRevision')=?
            AND json_extract(c.book,'$.costTrial.parent') IS json_extract(a.book,'$.costTrial.parent')
            AND json_extract(c.book,'$.personalProfile.capital')=json_extract(a.book,'$.personalProfile.capital')
        WHERE a.lifecycle='RUNNING' AND json_extract(a.book,'$.profileRevision')=?
            AND (t.control=0 OR json_type(a.book,'$.members')='array') ORDER BY t.job IS NULL DESC,a.id DESC""",
        (revision, revision)).fetchall()
    cache, result = {}, []
    prior = latest(db, revision, through)
    for row in rows:
        if accounts is not None and row["id"] not in accounts:
            continue
        try:
            if not through:
                raise ValueError("交易日历尚未覆盖")
            data = analyze(db, store, row, through, cache)
        except ValueError as error:
            data = dict(days=0, verdict=Verdict.INCOMPLETE, reason=str(error))
        changed, verdict = prior.get(row["id"], (None, None))
        if data["verdict"] in (Verdict.EXCLUDED, Verdict.LEADING):
            changed, verdict = through, data["verdict"]
        result.append(dict(data, costParent=row["costParent"], firstDay=row["firstDay"], id=row["id"], job=row["job"], peer=row["peer"], name=row["name"],
                           excluded=verdict == Verdict.EXCLUDED, decisionDate=changed))
    return result


def pending_reviews(db, store, now, through):
    from .personal_profile import current

    revision, _ = current(db)
    pending = {row[0] for row in db.execute("""SELECT a.id FROM paper_account a JOIN paper_point p ON p.id=a.id
        LEFT JOIN paper_simulation_tier t ON t.version=a.id
        WHERE json_extract(a.book,'$.profileRevision')=? AND a.lifecycle='RUNNING' AND coalesce(t.control,0)=0
          AND p.at=? AND NOT EXISTS (SELECT 1 FROM personal_review WHERE account=a.id AND day=?)""",
        (revision, through + "T15:00:00+08:00", through))}
    if not pending:
        return []
    result = reviews(db, revision, store, now, accounts=pending)
    return [(r["id"], through, revision, r["verdict"], json.dumps(r, ensure_ascii=False, allow_nan=False), now.isoformat())
            for r in result if r.get("end") == through]


def record(lab, now):
    through = cutoff(now)
    if not through:
        return
    with lab.db() as db:
        lab.jobs.schema(db)
        # Release the read snapshot before requesting a writer. Rebuild once on a concurrent commit.
        for _ in range(2):
            db.execute("BEGIN")
            version = db.execute("PRAGMA data_version").fetchone()[0]
            rows = pending_reviews(db, lab.index_store, now, through)
            if not rows:
                return
            db.commit()
            db.execute("BEGIN IMMEDIATE")
            if db.execute("PRAGMA data_version").fetchone()[0] == version:
                db.executemany("INSERT OR IGNORE INTO personal_review VALUES(?,?,?,?,?,?)", rows)
                return
            db.rollback()


DIRECTIONS = {
    "LOTS": "检查整手和分配预算导致的持仓缺口，尝试按含费一手金额顺延候选。",
    "COST": "针对小额成交触发最低佣金，验证减少微调能否改善扣费结果。",
    "TURNOVER": "检查同日买卖和换仓，验证延迟替换或提高新仓门槛的净效果。",
    "LOSS": "分析拖累较大的持仓，验证入场条件或风险退出能否减少亏损。",
    "DISCOVER": "从可用日频信息提出独立假设，保留可证伪的同条件对照。",
}


def brief(reports, previous=(), *, lots=False):
    """Only forward aggregates are model input. The original daily evidence stays local."""
    fields = ("net", "drawdown", "fills", "turnover", "switchDays", "fees", "minimumFees", "unfilled",
              "targets", "missed", "zeroLots", "lossCount")
    samples, issues = [], set()
    for row in reports:
        if not row.get("main") or row.get("costParent"):
            continue
        main = row["main"]
        sample = {k: row[k] for k in ("id", "job", "start", "end", "days", "benchmark", "verdict", "excluded")}
        sample.update({k: main[k] for k in fields})
        sample["controlNet"] = (row.get("control") or {}).get("net")
        sample["worstNet"] = min((r["net"] for r in main["losers"]), default=None)
        costs = main.get("costs", {})
        if "total" in costs:
            sample.update(micro=costs["total"]["micro"], premium=costs["total"]["premium"],
                          trades={key: row["fills"] for key, row in costs["groups"].items()},
                          peakWeight=(costs["concentration"] or {}).get("peak"))
        samples.append(sample)
        if main["missed"]:
            issues.add("LOTS")
        if main["switchDays"]:
            issues.add("TURNOVER")
        if main["minimumFees"] and (sample.get("micro", 0) or main["switchDays"] or "total" not in costs):
            issues.add("COST")
        if main["lossCount"]:
            issues.add("LOSS")
        if len(samples) >= 6:
            break
    options = [key for key in DIRECTIONS if key in issues] or ["DISCOVER"]
    topic = "LOTS" if lots else min(options, key=lambda k: previous.count(k))
    return dict(topic=topic, idea=DIRECTIONS[topic], samples=samples,
                through=max((r["end"] for r in samples), default=None))
