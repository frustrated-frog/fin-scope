"""Close-to-next-open industry trials and post-filing intraday trials."""

from bisect import bisect_right
from collections import defaultdict
from contextlib import closing
from datetime import datetime
import hashlib
import json
import sqlite3
from statistics import fmean
from types import SimpleNamespace

from ..research_fundamentals import FinancialHistory
from .alpha_formula import compile_score
from .engine import new_book, execute

START, SPLIT, END = "2026-09-07", "2026-10-26", "2026-12-01"
CAPITALS = (10000, 100000)
LABELS = {
    "catch": "A01 · 行业扩散补涨",
    "lead": "行业领涨",
    "peer": "强行业等额抽样",
    "hold": "被动等额持有",
    **{str(n): f"A02 · 财报反应 {n} 日" for n in (5, 10, 20)},
}


def read(root, name):
    return closing(sqlite3.connect((root / name).resolve().as_uri() + "?mode=ro", uri=True))


def lot(code):
    return 200 if code.startswith(("688", "689")) else 100


def opening(db, code, day, price):
    key = code + (".SH" if code.startswith("6") else ".SZ")
    stamps = [day + "T09:" + str(t) + ":00" for t in (35, 40, 45, 50)]
    for table in ("overnight_historical_minute", "overnight_minute"):
        rows = dict(
            db.execute(
                f"SELECT ended_at,payload FROM {table} WHERE code=? AND ended_at BETWEEN ? AND ?",
                (key, stamps[0], stamps[-1]),
            )
        )
        if not all(t in rows for t in stamps[:3]):
            continue
        bars = [json.loads(rows[t]) for t in stamps if t in rows]
        if abs(bars[0]["open"] / price - 1) > 0.01 or any((b.get("amount") or 0) <= 0 for b in bars[:3]):
            continue
        confirmed = bars[2]["close"] > bars[0]["open"]
        if len(bars) == 3:
            return confirmed, None
        b = bars[-1]
        scale = price / bars[0]["open"]
        return confirmed, SimpleNamespace(
            volume=(b.get("amount") or 0) / max(0.01, b["high"]),
            **{k: b[k] * scale for k in ("open", "low", "high")},
        )
    return None, None


class Panel:
    def __init__(self, root, end=END):
        self.root = root
        self.prices = defaultdict(dict)
        self.index = {}
        self.names = {}
        self.groups = {}
        self.events = defaultdict(dict)
        self.missing_openings = {}
        self.cover = defaultdict(lambda: [0, 0, 0, 0])
        hist = FinancialHistory(root, end, end)
        for records in hist.valuations.values():
            self.names.update({c: row[0] for c, row in records.items()})
        with read(root, "market-data-snapshots.db") as db:
            for key, raw in db.execute(
                "SELECT symbol_key,payload_json FROM market_data_snapshot WHERE capability='DAILY_BARS'"
            ):
                if key != "SH:000300" and not key.startswith(("SH:60", "SH:68", "SZ:00", "SZ:30")):
                    continue
                for b in json.loads(raw)["data"]:
                    d = b["trade_date"]
                    if not (
                        "2026-07-15" <= d <= end
                        and b.get("adjustment") == "QFQ"
                        and b.get("is_complete")
                        and min(b["low"], b["open"], b["close"]) > 0
                    ):
                        continue
                    if key == "SH:000300":
                        self.index[d] = b
                    elif b["volume"] and b.get("amount"):
                        self.prices[d][key[3:]] = SimpleNamespace(
                            **{k: b[k] for k in ("open", "high", "low", "close", "volume", "amount")}
                        )
        self.days = sorted(self.index)
        from ..forecast.trading_calendar import consecutive_observed_sessions
        from datetime import date

        if any(
            not consecutive_observed_sessions(date.fromisoformat(a), date.fromisoformat(b))
            for a, b in zip(self.days, self.days[1:])
        ):
            raise ValueError("沪深 300 交易日序列存在缺口")
        reports = defaultdict(set)
        for r in hist.versions:
            i = bisect_right(self.days, r["effective"][:10])
            if (
                0 < i < len(self.days)
                and r["revision"] == r["notice"]
                and (r["profit"] or 0) > 0
                and (r["roe"] or 0) > 0
            ):
                reports[self.days[i]].add(r["code"])
        supplement = root / "alpha-openings.json"
        self.supplement = json.loads(supplement.read_bytes()) if supplement.exists() else {}
        with read(root, "overnight-research.db") as db:
            for i, d in enumerate(self.days):
                if d >= START and i >= 21:
                    self.build(i, hist.industries(self.days[i - 1]), reports[d], db)

    def build(self, i, members, filings, db):
        d, prev = self.days[i], self.days[i - 1]
        history = [self.prices[t] for t in self.days[i - 21 : i]]
        sectors = defaultdict(list)
        for c, sector in members.items():
            if not sector or not all(c in p for p in history):
                continue
            bars = [p[c] for p in history]
            amount = fmean(b.amount for b in bars[:-1])
            if amount < 20000000:
                continue
            last = bars[-1].close
            sectors[sector].append(
                (
                    c,
                    last / bars[-6].close - 1,
                    last / bars[-2].close - 1,
                    bars[-1].amount / amount,
                    last / bars[0].close - 1,
                )
            )
        market = self.index[prev]["close"] / self.index[self.days[i - 6]]["close"] - 1
        groups = []
        for sector, rows in sectors.items():
            if len(rows) < 5:
                continue
            self.cover[d][0] += len(rows)
            mean = fmean(x[1] for x in rows)
            strong = mean > market and fmean(x[1] > 0 for x in rows) >= 0.6 and fmean(x[3] for x in rows) > 1
            groups.append((mean, sector, strong, rows))
            if not filings:
                continue
            gaps = {
                c: self.prices[d][c].open / history[-1][c].close - 1 for c, *_ in rows if c in self.prices[d]
            }
            if len(gaps) < 5:
                continue
            threshold = max(0, fmean(gaps.values()), self.index[d]["open"] / self.index[prev]["close"] - 1)
            for c in filings.intersection(gaps):
                if gaps[c] <= threshold:
                    continue
                self.cover[d][1] += 1
                ok, bar = opening(db, c, d, self.prices[d][c].open)
                if ok is None or (ok and bar is None):
                    from .alpha_backfill import supplemental_window

                    extra, fill = supplemental_window(
                        self.supplement.get(d + "/" + c, []), self.prices[d][c].open
                    )
                    if extra is not None and (ok is None or extra == ok):
                        ok, bar = extra, fill
                    else:
                        self.missing_openings[d + "/" + c] = self.prices[d][c].open
                self.cover[d][2] += ok is not None
                if ok:
                    self.cover[d][3] += 1
                    self.events[d][c] = (gaps[c], sector, bar)
        self.groups[d] = sorted(groups, reverse=True)





def candidates(panel, day, key, spec):
    if key == "quality":
        for _, c, sector, note in panel.quality[day]:
            yield c, sector, panel.prices[day].get(c), note
        return
    if key.isdigit():
        for code, (gap, sector, bar) in sorted(panel.events[day].items(), key=lambda x: (-x[1][0], x[0])):
            yield code, sector, bar, f"利润同比增长，跳空 {gap:.1%} 强于行业和指数，首 15 分钟收涨"
        return
    groups = panel.groups[day]
    ranked = []
    if key == "ai":
        from .alpha_inputs import ResearchInputs, EXTRA

        evaluate = compile_score(spec["formula"])
        extended = evaluate.fields & EXTRA
        if extended and not hasattr(panel, "research_inputs"):
            panel.research_inputs = ResearchInputs(panel)
        i = panel.days.index(day)
        session_index = i
        market = panel.index[panel.days[i - 1]]["close"] / panel.index[panel.days[i - 6]]["close"] - 1
        history = [panel.prices[d] for d in panel.days[i - 21 : i]]
    for i, (mean, sector, strong, rows) in enumerate(groups):
        if key not in ("hold", "ai") and (not strong or i >= (len(groups) + 4) // 5):
            continue
        breadth = fmean(x[1] > 0 for x in rows)
        if key == "ai" and extended:
            sector20 = fmean(x[4] for x in rows)
            sector1 = fmean(x[2] for x in rows)
        for c, r5, r1, vol, r20 in rows:
            if key == "catch" and not (r5 < mean and r1 > 0 and vol > 1):
                continue
            note = f"行业 5 日 {mean:+.1%}，个股 {r5:+.1%}，成交额 {vol:.1f} 倍"
            if key == "ai":
                bars = [h[c] for h in history]
                returns = [b.close / a.close - 1 for a, b in zip(bars, bars[1:])]
                risk = max(0, fmean(r * r for r in returns) - fmean(returns) ** 2) ** 0.5
                lo, hi = min(b.low for b in bars[1:]), max(b.high for b in bars[1:])
                other = {}
                if extended:
                    other = panel.research_inputs.values(panel, session_index, c)
                    other.update(
                        sector20=sector20,
                        excess1=r1 - sector1,
                        market20=panel.index[panel.days[session_index - 1]]["close"]
                        / panel.index[panel.days[session_index - 21]]["close"]
                        - 1,
                    )
                score = evaluate(
                    dict(
                        **other,
                        r1=r1,
                        r5=r5,
                        r20=r20,
                        industry=mean,
                        breadth=breadth,
                        market=market,
                        vol=vol,
                        risk=risk,
                        location=(bars[-1].close - lo) / (hi - lo) if hi > lo else 0.5,
                    )
                )
                if score <= 0:
                    continue
                rank = (0, -score)
                note += f"，模型分 {score:.3f}"
            elif key in ("hold", "peer"):
                rank = (0 if key == "hold" else i, hashlib.sha256(c.encode()).digest())
            else:
                rank = (i, r5 if key == "catch" else -r5)
            ranked.append((rank, c, sector, note))
    for _, c, sector, note in sorted(ranked):
        yield c, sector, panel.prices[day].get(c), note


def replay(panel, days, key, capital, spec=None, resume=None, settlements=None, raw_tape=None):
    book = new_book(capital)
    positions = book["positions"]
    curve, orders = [], []
    equity = peak = capital
    drawdown = stale = 0
    duration = int(key) if key.isdigit() else spec["days"] if spec else 10
    base = panel.index[panel.days[panel.days.index(days[0]) - 1]]["close"]
    if resume:
        book, base = resume["book"], resume["base"]
        positions = book["positions"]
        curve, orders = resume["curve"], resume["orders"]
        equity, peak, stale, drawdown = resume["equity"], resume["peak"], resume["stale"], resume["dd"]
        ix = panel.days.index(days[0])
        if curve[-1]["day"] != panel.days[ix - 1]:
            raise ValueError("前向模拟缺少衔接估值")
    for j, d in enumerate(days, start=len(curve)):
        prices = panel.prices[d]
        prev = panel.prices[panel.days[panel.days.index(d) - 1]]

        def order(code, side, bar, note, sector):
            at = d + ("T09:45" if key.isdigit() and side == "BUY" else "T09:30")
            req = dict(
                code=code,
                name=panel.names.get(code, code),
                sector=sector,
                side=side,
                available=at,
                budget=equity / 3,
                note=note,
            )
            event = (
                execute(book, req, bar, datetime.fromisoformat(at))
                if bar
                else dict(req, action="未成交", reason="缺少成交行情")
            )
            orders.append(event)
            return event

        if settlements is not None:
            from . import research_rights
            research_rights.capture(book,d)
            if d in settlements:
                book = settlements[d][key]["book"]
                positions = book["positions"]
                orders.extend(settlements[d][key]["orders"])
        else:
            exited = set()
            strong = {s for _, s, v, _ in panel.groups[d] if v}
            for c, pos in list(positions.items()):
                age = j - pos["start"]
                stop = spec["stop"] / 100 if spec else 0.06
                weakened = key in ("catch", "lead", "peer") and age >= 3 and pos["sector"] not in strong
                note = (
                    "持有期满"
                    if age >= duration
                    else "行业强度减弱"
                    if weakened
                    else "收盘触发止损"
                    if pos["mark"] <= pos["entry"] * (1 - stop)
                    else ""
                )
                if note and key != "hold":
                    exited.add(c)
                    order(c, "SELL", prices.get(c), note, pos["sector"])
            sectors = {p["sector"] for p in positions.values()}
            slots = 3 - len(positions)
            if slots and (key != "hold" or j == 0):
                for c, s, b, note in candidates(panel, d, key, spec):
                    if (
                        c in exited
                        or c in positions
                        or s in sectors
                        or prev[c].close * lot(c) + 5 > equity / 3
                    ):
                        continue
                    sectors.add(s)
                    e = order(c, "BUY", b, note, s)
                    if e["action"] == "成交":
                        positions[c].update(start=j, entry=e["price"], mark=e["price"], sector=s)
                    slots -= 1
                    if not slots:
                        break
        equity = book["cash"] + book.get("dividendReceivable",0)
        for c, p in positions.items():
            mark = raw_tape.close(c, d) if raw_tape else (prices[c].close if c in prices else None)
            if mark is not None:
                p["mark"] = mark
            else:
                stale += 1
            equity += p["mark"] * sum(n for _, n in p["lots"])
        peak = max(equity, peak)
        drawdown = max(drawdown, 1 - equity / peak)
        curve.append(
            dict(
                day=d,
                net=equity / capital - 1,
                index=panel.index[d]["close"] / base - 1,
                weight=(equity-book["cash"]-book.get("dividendReceivable",0))/equity,
                fees=book["fees"],
                **(dict(rights=research_rights.unresolved(book),halted=drawdown>=0.10) if settlements is not None else {}),
            )
        )
    return dict(
        key=key,
        capital=capital,
        label=LABELS.get(key, (spec or {}).get("title")),
        curve=curve,
        orders=orders,
        net=curve[-1]["net"],
        excess=curve[-1]["net"] - curve[-1]["index"],
        dd=drawdown,
        fees=book["fees"],
        fills=book["fills"],
        stale=stale,
        open=len(positions),
        book=book,
        base=base,
        equity=equity,
        peak=peak,
    )


def gate(rows, key):
    issues = []
    for cap in CAPITALS:
        group = {x["key"]: x for x in rows if x["capital"] == cap}
        row = group[key]
        fills = [e for e in row["orders"] if e["action"] == "成交"]
        controls = ["hold", "lead", "peer"] if key == "catch" else ["hold"]
        checks = [
            (row["net"] > 0, "扣费未盈利"),
            (row["excess"] > 0, "未赢指数"),
            (all(group[k]["fills"] and row["net"] > group[k]["net"] for k in controls), "未赢可交易对照"),
            (row["dd"] <= 0.1, "回撤超 10%"),
            (not any(group[k]["stale"] for k in controls + [key]), "估值有缺口"),
            (sum(e["side"] == "BUY" for e in fills) - row["open"] >= 5, "完整交易不足 5 次"),
            (len({e["available"] for e in fills if e["side"] == "BUY"}) >= 3, "入场不足 3 天"),
        ]
        reasons = [note for ok, note in checks if not ok]
        if reasons:
            issues.append(f"{cap // 10000} 万 · " + "、".join(reasons))
    return issues


def baseline(panel):
    results = {}
    for label, days in (
        ("开发", [d for d in panel.groups if d < SPLIT]),
        ("检验", [d for d in panel.groups if SPLIT <= d <= END]),
    ):
        if not days or (label == "检验" and days[-1] != END) or min(panel.cover[d][0] for d in days) < 30:
            raise ValueError("历史行业或行情不足")
        results[label] = [replay(panel, days, k, cap) for cap in CAPITALS for k in LABELS]
    return dict(
        results=results,
        coverage=dict(panel.cover),
        gates={k: gate(results["检验"], k) for k in ("catch", "10")},
    )
