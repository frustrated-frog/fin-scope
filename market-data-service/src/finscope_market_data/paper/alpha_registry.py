"""Stable research version identities and read-only links to independently owned ledgers."""

from contextlib import closing
import json
import sqlite3
from datetime import date

from ..forecast.trading_calendar import next_session
from .alpha_daily import get
from .alpha_research_accounts import CAPITAL, FILE, REFERENCE
from .engine import new_book

ORIGINAL = "2026-12-02"
FAMILIES = {"A03": "a03", "A04": "quality", "A05": "lead5", "A06": "rev2", "A07": "event"}
ARMS = {"fixed": "固定规则", "managed": "AI 管理", "rev2": "两日反转", "event": "事件驱动",
        "ai": "提案规则", "hold": "被动对照"}


def write_versions(root, versions):
    with closing(sqlite3.connect(root / "paper-trading.db", timeout=10)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS alpha_strategy_version
                   (id TEXT PRIMARY KEY, proposal_day TEXT UNIQUE, definition TEXT NOT NULL)""")
        db.executemany("INSERT INTO alpha_strategy_version VALUES(?,?,?) ON CONFLICT(id) DO NOTHING",
                       [(v["id"], v.get("date"), json.dumps(v, ensure_ascii=False)) for v in versions])


def daily_version(record):
    day, spec = record["date"], record["spec"]
    id_ = "A03" if day == ORIGINAL and spec["title"].startswith("A03") else "AI-" + day
    return dict(id=id_, title=spec["title"], date=day, rationale=spec["rationale"], rule=spec["formula"],
                days=spec["days"], stop=spec["stop"], method="a03" if id_ == "A03" else "ai",
                model=record.get("model"), source=spec.get("source"), prediction=spec.get("prediction"),
                falsifier=spec.get("falsifier"), comparison=spec.get("comparison"))


def bootstrap(root):
    versions = [daily_version(get(p)) for p in sorted((root / "alpha-daily").glob("*.json"))]
    mechanisms = get(root / "alpha-mechanisms.json", {})
    quality = get(root / "alpha-quality.json")
    if quality:
        versions.append(dict(id="A04", title="A04 · 盈利增长与合理估值", method="quality", days=20, stop=8,
                             rationale="从已披露的盈利增长中寻找估值仍合理的公司。",
                             rule="非 ST、ROE 及营收增长为正、利润增长超过 10%、0 < PE ≤ 30，按封顶利润增长除以 PE 排序。"))
    for id_ in ("A05", "A06", "A07"):
        method = FAMILIES[id_]
        if method in mechanisms.get("methods", {}):
            title, days, rule = mechanisms["methods"][method]
            versions.append(dict(id=id_, title=title, method=method, days=days, stop=6, rationale=rule, rule=rule))
    if (root/"alpha-opportunity-study-v2.json").is_file():
        for family,days,rule in (("A03",5,"Sol 比较机会与现金，盘中突破确认后挂出下一根可执行委托。"),
                ("A06",3,"历史冲击、行业广度、企稳及风险排序。回踩确认后入场，反弹兑现、止损或到期退出。"),
                ("A07",5,"Sol 基于有可得时间的事件评估经济影响。在事件之后的盘中量价确认后入场，利好兑现或撤销退出。")):
            versions.append(dict(id=family+"@2",revision=2,title=family+" V2 · "+{"A03":"机会管理","A06":"回踩确认","A07":"事件重估"}[family],
                                 method=family.lower()+"_v2",rationale=rule,rule=rule,days=days,stop=6))
    write_versions(root, versions)


def history(report, key):
    out = []
    for phase in ("开发", "检验"):
        for r in (report or {}).get("results", {}).get(phase, []):
            if r["key"] == key and r["curve"]:
                out.append(dict(phase=phase, start=r["curve"][0]["day"], end=r["curve"][-1]["day"],
                                **{k: r[k] for k in ("capital", "net", "excess", "dd", "fills", "fees")}))
    return out


def account(v, arm, first, status, book, curve, plans):
    holdings = []
    for c, p in book["positions"].items():
        shares = sum(n for _, n in p["lots"])
        holdings.append(dict(code=c, name=p.get("name", c), sector=p.get("sector"), shares=shares,
                             mark=p["mark"], cost=p["cost"]/shares, pnl=round(shares*p["mark"]-p["cost"], 2),
                             since=min(d for d,_ in p["lots"])))
    return dict(id=v["id"] + "/" + arm, strategy=v["id"], title=v["title"] + " · " + ARMS[arm],
                management="AI 管理" if arm == "managed" else "固定规则", first=first, state=status,
                capital=CAPITAL, cash=book["cash"], fees=book["fees"], fills=book["fills"], holdings=holdings,
                receivable=book.get("dividendReceivable",0),equity=round(book["cash"] + book.get("dividendReceivable",0)+sum(h["shares"] * h["mark"] for h in holdings), 2),
                curve=curve, sessions=plans, benchmark="沪深 300")


def research_account(v, ledger, arm, pair):
    curve = [dict(day=r["day"], net=r[arm] / CAPITAL - 1, index=r["index"] / ledger["indexBase"] - 1,
                  weight=r.get(arm+"Weight"),fees=r.get(arm+"Fees"),rights=r.get(arm+"Rights",[]),stale=r.get(arm + "Stale", []), halted=bool(r.get(arm + "Halt"))) for r in ledger["curve"]]
    plans = []
    for d, p in sorted(ledger["plans"].items(), reverse=True)[:90]:
        block = p.get("arms" if pair else "accounts", {}).get(arm, {})
        matched = p.get("execution", {}).get(arm)
        candidates = p.get("candidates", [] if pair else {})
        ranked = candidates if pair else candidates.get(arm, [])
        if matched:
            orders = matched["events" if pair else "orders"]
        else:
            attempts = p.get("openingQuoteAttempts", {})
            orders = [
                dict(o, openingQuotes=attempts[o["code"]]) if o["code"] in attempts else o
                for o in block.get("orders", [])
            ]
        plans.append(dict(day=d, asOf=p.get("asOf"), frozen=p.get("frozen"), status=p.get("status"),matched=p.get("matched"),
                          reason=block.get("reason"), model=block.get("model"), coverage=p.get("coverage"),
                          priorHoldings=block.get("book",{}).get("positions",{}),targets=block.get("targets",{}),equity=block.get("equity"),issues=block.get("issues", {}), candidates=ranked,
                          orders=orders))
    return account(v, arm, ledger["first"], ledger["status"], ledger["books"][arm], curve, plans)


def daily_account(v, record, arm):
    latest = next((r for r in record["results"].get("前向模拟", []) if r["key"] == arm), {})
    p = record.get("plan") or {}
    matched = (p.get("settlement") or {}).get(arm)
    by_day = {}
    for e in latest.get("orders", []):
        d = e["available"][:10]
        by_day.setdefault(d, dict(day=d, status="已结算", orders=[], candidates=[]))["orders"].append(e)
    for d in record.get("missed", []):
        by_day[d] = dict(day=d, status="漏跑 · 未补单", orders=[], candidates=[])
    if p:
        by_day[p["day"]] = dict(day=p["day"], frozen=p.get("stamp"),
                                status="已撮合" if matched else by_day.get(p["day"], {}).get("status", "已冻结"),
                                orders=(matched or p["accounts"][arm])["orders"], candidates=[])
    last = latest.get("curve") or []
    book = latest.get("book") or new_book(CAPITAL)
    if matched and (not last or p["day"] > last[-1]["day"]):
        book = matched["book"]
    first = next_session(date.fromisoformat(record["enabled"]))
    return account(v, arm, str(first) if first else None, "按冻结提案运行", book, last,
                   [by_day[d] for d in sorted(by_day, reverse=True)[:90]])


def snapshot(root):
    with closing(sqlite3.connect((root/"paper-trading.db").resolve().as_uri()+"?mode=ro", uri=True)) as db:
        versions = [json.loads(s) for s, in db.execute("SELECT definition FROM alpha_strategy_version ORDER BY id")]
    pair = get(root / "a03-research-pair.json")
    ledger = get(root / FILE)
    mechanisms = get(root / "alpha-mechanisms.json")
    quality = get(root / "alpha-quality.json")
    reference = get(root / REFERENCE)
    accounts = []
    for v in versions:
        id_, key = v["id"], v["method"]
        daily = get(root / "alpha-daily" / (v["date"] + ".json")) if v.get("date") else None
        accounts_for_version = []
        if id_ == "A03" and pair:
            accounts_for_version.extend(research_account(v, pair, k, True) for k in ("fixed", "managed"))
        if key in ("rev2", "event") and ledger:
            accounts_for_version.append(research_account(v, ledger, key, False))
        if daily and daily.get("enabled"):
            accounts_for_version.extend(daily_account(v, daily, k) for k in ("ai", "hold"))
        v["accounts"] = [a["id"] for a in accounts_for_version]
        accounts.extend(accounts_for_version)
        v["history"] = history(quality if key == "quality" else mechanisms if id_ in FAMILIES else daily, key)
        v["reference"] = history(reference, key) if key in ("rev2","event") else []
        v["status"] = "研究模拟" if v["accounts"] else "仅历史研究" if v["history"] else "等待回测"
    from .opportunity_terminal import research_accounts
    research_accounts(root,accounts)
    for v in versions:
        v["accounts"]=[a["id"] for a in accounts if a["strategy"]==v["id"]]
        if v.get("revision")==2:
            v["status"]="研究模拟" if v["accounts"] else "独立版本 · 待开户"
    with closing(sqlite3.connect(root/"paper-trading.db")) as db:
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        native=sum(db.execute("SELECT count(*) FROM "+t+" WHERE lifecycle='RUNNING'").fetchone()[0]
                   for t in ("paper_account","portfolio_account") if t in tables)
    return dict(versions=versions, accounts=accounts,running=native+sum(a["lifecycle"]=="RUNNING" for a in accounts))
