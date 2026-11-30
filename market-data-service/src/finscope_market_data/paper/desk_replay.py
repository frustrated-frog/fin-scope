"""Research-only capital and execution replays on frozen decisions and five-minute bars."""
from collections import defaultdict
from datetime import datetime, timedelta
from functools import lru_cache
from math import ceil, sqrt
from statistics import median
from types import SimpleNamespace
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from . import walk_forward
from .actions import apply_entitlements
from .engine import INTERVAL, execute, money, new_book
from .investment_budget import target_shares


class StudyQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    mode: Literal["capacity", "execution", "master", "market"]
    version: int = Field(gt=0)
    second: int | None = Field(default=None, gt=0)
    capital: float = Field(default=10000, ge=1000, le=100_000_000)
    split: int = Field(default=50, ge=1, le=99)
    participation: float = Field(default=.05, gt=0, le=.2)
    impactBps: float = Field(default=10, ge=0, le=200)
    slots: int = Field(default=6, ge=1, le=48)
    parent: int = Field(default=0, ge=0)
    date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


@lru_cache(maxsize=4)
def bars_for(jobs, digests, start, end):
    frames = defaultdict(dict)
    for digest in digests:
        data = jobs.snapshot_payload(digest)
        for code, rows in data["bars"].items():
            for at, op, hi, lo, cl, vol, amount, est, *extra in rows:
                if at < data["eligibleFrom"] or not start <= at[:10] <= end:
                    continue
                frames[at][code] = SimpleNamespace(open=op, high=hi, low=lo, close=cl, volume=vol,
                                                   amount=amount, estimated=est, actions=extra[1] if extra else [])
    return dict(sorted(frames.items()))


def load(lab, version):
    with lab.db() as db:
        spec, h, _ = walk_forward.source(db, version)
    frames = bars_for(lab.jobs, tuple(h["classicSnapshots"]), h["firstDay"], h["lastDay"])
    if not frames or not h.get("decisions"):
        raise ValueError("此版本没有可回放的五分钟行情或决策")
    return dict(version=version, name=spec["rule"]["name"], history=h, frames=frames,
                feeLimit=spec["rule"]["recipe"]["maxFeeBps"], codes=spec["codes"])


def shares(book, code):
    return sum(q for _, q in book["positions"].get(code, {}).get("lots", []))


def equity(book, marks):
    return money(book["cash"] + book.get("dividendReceivable", 0) +
                 sum(shares(book, c) * marks[c] for c in book["positions"]))


def fill(book, code, side, amount, bar, end, query, available, fee_limit=0, prior_volume=0):
    if not bar or bar.estimated or amount <= 0:
        return None
    # Submit size before seeing the execution bar. Impact is a scenario against prior measured volume.
    impact = query.impactBps / 10000 * sqrt(min(1., amount / prior_volume)) if prior_volume else query.impactBps / 10000
    order = dict(code=code, side=side, maxShares=amount, planAt=(end - INTERVAL).isoformat(),
                 available=(end - INTERVAL).isoformat(), maxFeeBps=fee_limit)
    result = execute(book, order, bar, end, participation=query.participation,
                     extra_slippage=impact, liquidity_left=available)
    return result if result["action"] == "成交" else None


def replay(sources, budgets, query):
    # Each sleeve owns its actual lots and cash. All sleeves consume the same per-bar liquidity.
    sleeves = []
    for source, budget in zip(sources, budgets):
        h = source["history"]
        plans = {p["at"]: p for p in h["plans"]}
        decisions = {d["at"]: d["targets"] for d in h["decisions"]}
        sleeves.append(dict(book=new_book(budget), source=source, plans=plans, decisions=decisions,
                            pending={}, start=budget, slip=0., requested=defaultdict(int), filled=defaultdict(int)))
    common = sorted(set.intersection(*(set(s["frames"]) for s in sources)))
    if not common or any(not any(t in s["decisions"] for t in common) for s in sleeves):
        raise ValueError("所选策略缺少共同回放时段或共同区间内的目标")
    marks, previous, curve, volumes = {}, {}, [], defaultdict(lambda: defaultdict(float))
    for at in common:
        end = datetime.fromisoformat(at)
        bars = {}
        for source in sources:
            for c, bar in source["frames"][at].items():
                if c in bars and vars(bars[c]) != vars(bar):
                    raise ValueError("相同证券的冻结行情不一致，无法合账")
                bars[c] = bar
        left = {c: int(b.volume * query.participation) for c,b in bars.items()}
        for sleeve in sleeves:
            book, pending = sleeve["book"], sleeve["pending"]
            for c,b in bars.items():
                apply_entitlements(book, c, b.actions)
            for c, order in sorted(pending.items(), key=lambda item: (item[1]["side"] == "BUY", item[0])):
                if end - INTERVAL < order["available"] or at > order["expires"] or not order["remain"] or c not in bars:
                    continue
                event = fill(book, c, order["side"], order["remain"], bars[c], end, query, left[c],
                             sleeve["source"]["feeLimit"], previous.get(c))
                if event:
                    q = event["quantity"]
                    left[c] -= q
                    order["remain"] -= q
                    sleeve["filled"][c] += q
                    sign = 1 if order["side"] == "BUY" else -1
                    sleeve["slip"] += sign * q * (event["price"] - bars[c].open)
            for c,b in bars.items():
                marks[c] = b.close
                book["anchors"].setdefault(c, b.close)
            if at in sleeve["plans"] or at in sleeve["decisions"]:
                plan = sleeve["plans"].get(at, {})
                weights = sleeve["decisions"].get(at)
                if weights is None:
                    weights = {c: leg["weight"] for c,leg in plan["legs"].items()}
                    affected = set(weights)
                else:
                    affected = set(weights) | set(book["positions"])
                    pending.clear()
                nav = equity(book, marks)
                for c in affected:
                    pending.pop(c, None)
                    if c not in marks:
                        continue
                    diff = target_shares(c, weights.get(c, 0.), nav, marks[c]) - shares(book, c)
                    if diff:
                        sleeve["requested"][c] += abs(diff)
                        pending[c] = dict(side="BUY" if diff > 0 else "SELL", remain=abs(diff),
                                          available=end + timedelta(seconds=3),
                                          expires=plan.get("expires", at[:10] + "T15:00:00+08:00"))
        for c,b in bars.items():
            if not b.estimated:
                previous[c] = b.volume
                volumes[c][at[:10]] += b.volume
        if at[11:16] == "15:00" or at == common[-1]:
            curve.append(dict(day=at[:10], equity=money(sum(equity(s["book"], marks) for s in sleeves))))
    capital = sum(budgets)
    total = curve[-1]["equity"]
    details, holdings = [], []
    for s in sleeves:
        b = s["book"]
        details.append(dict(version=s["source"]["version"], budget=s["start"], cash=b["cash"],
                            equity=equity(b, marks), fees=b["fees"], fills=b["fills"], receivable=b.get("dividendReceivable",0)))
        for c in set(s["requested"]) | set(b["positions"]):
            qty = shares(b,c)
            daily = list(volumes[c].values())[-20:]
            holdings.append(dict(version=s["source"]["version"], code=c, shares=qty, value=money(qty*marks[c]),
                                 requested=s["requested"][c], filled=s["filled"][c],
                                 exitDays=ceil(qty/(median(daily)*query.participation)) if qty and daily and median(daily)>0 else (None if qty else 0)))
    fees = money(sum(d["fees"] for d in details))
    slip = money(sum(s["slip"] for s in sleeves))
    requested, filled = (sum(h[k] for h in holdings) for k in ("requested","filled"))
    return dict(capital=capital, net=total/capital-1, gross=(total+fees+slip)/capital-1, fees=fees,
                slippage=slip, completion=filled/requested if requested else None, equity=total, sleeves=details,
                holdings=sorted(holdings,key=lambda h:(h["filled"]-h["requested"],-h["value"],h["code"])), curve=curve)


def execution(source, query):
    frames = source["frames"]
    parents = []
    seen = set()
    for order in source["history"]["trades"]:
        code, at = order.get("code"), order["at"]
        key = (order.get("planAt"), code, order.get("side"))
        if order.get("action") != "信号" or not order.get("maxShares") or key in seen:
            continue
        bar = frames.get(at, {}).get(code)
        if bar:
            seen.add(key)
            parents.append(dict(at=at, available=order["available"], code=code, side=order["side"],
                                quantity=order["maxShares"], price=bar.close))
    if query.parent >= len(parents):
        raise ValueError("没有对应的历史指令，请选择其他时点")
    p = parents[query.parent]
    code, at, quantity = p["code"], p["at"], p["quantity"]
    lot = 200 if code.startswith(("688","689")) else 100
    available = datetime.fromisoformat(p["available"])
    ticks = [t for t in frames if t[:10]==at[:10] and datetime.fromisoformat(t)-INTERVAL >= available][:query.slots]
    cases = []
    for method in ("Immediate","TWAP","POV"):
        book, done, path = new_book(query.capital), 0, []
        if p["side"]=="SELL":
            book["positions"][code] = dict(lots=[["0001-01-01",quantity]],cost=money(quantity*p["price"]))
        prior = frames[at][code]
        notional = 0.
        for index,t in enumerate(ticks,1):
            bar = frames[t].get(code)
            target = quantity if method=="Immediate" else (ceil(quantity/lot*index/query.slots)*lot if method=="TWAP"
                     else done + (int(prior.volume*query.participation/lot)*lot if prior and not prior.estimated else 0))
            sent = min(quantity-done, max(0,target-done))
            event = fill(book,code,p["side"],sent,bar,datetime.fromisoformat(t),query,None,source["feeLimit"],
                         prior.volume if prior and not prior.estimated else 0)
            if event:
                done += event["quantity"]
                notional += event["quantity"]*event["price"]
            path.append(dict(at=t,target=min(quantity,target),done=done,sent=sent))
            prior=bar
        last = next((frames[t][code].close for t in reversed(ticks) if code in frames[t]),p["price"])
        cases.append(dict(method=method,path=path,done=done,fees=book["fees"],fills=book["fills"],
                          shortfall=money((1 if p["side"]=="BUY" else -1)*(notional-done*p["price"]+(quantity-done)*(last-p["price"]))+book["fees"]) if ticks else None,
                          completion=done/quantity if quantity else None))
    return dict(parents=parents, target=quantity, cases=cases, parent=query.parent)


def market(source, query):
    frames = source["frames"]
    days = sorted({t[:10] for t in frames})
    day = query.date or days[-1]
    if day not in days:
        raise ValueError("所选日期不在冻结行情中")
    last = max(t for t in frames if t[:10]==day)
    pools = [p for p in source["history"]["universeTimeline"] if p["at"]<=last]
    if not pools:
        raise ValueError("该日缺少已登记的股票池")
    pool = max(pools,key=lambda p:p["at"])
    history = {c:{} for c in pool["codes"]}
    for t, bars in frames.items():
        if t>last:
            break
        for c in history.keys() & bars.keys():
            b = bars[c]
            r = history[c].setdefault(t[:10],dict(close=None,volume=0,measured=True,actions=False,through=t))
            r.update(close=b.close,volume=r["volume"]+b.volume,measured=r["measured"] and not b.estimated,
                     actions=r["actions"] or bool(b.actions),through=t)
    rows = []
    prev = days[days.index(day)-1] if days.index(day)>0 else None
    for c,h in history.items():
        cur, before = h.get(day), h.get(prev)
        ret = (cur["close"]/before["close"]-1 if cur and before and not cur["actions"]
               and cur["through"][11:16]==before["through"][11:16]=="15:00" else None)
        rows.append(dict(code=c,close=cur["close"] if cur else None,change=ret,
                         volume=cur["volume"] if cur and cur["measured"] else None))
    return dict(days=days,day=day,knownAt=pool["at"],rows=sorted(rows,key=lambda r:(r["change"] is None,-(r["change"] or 0))))


def analyze(lab, query):
    src = load(lab, query.version)
    codes = set(src["codes"])
    meta = dict(version=query.version, first=src["history"]["firstDay"], last=src["history"]["lastDay"])
    if query.mode=="execution":
        result = execution(src,query)
    elif query.mode=="market":
        result = market(src,query)
        codes.update(r["code"] for r in result["rows"])
    elif query.mode=="capacity":
        levels = sorted({min(100_000_000,query.capital*f) for f in (1,10,100,1000,10000) if query.capital*f>=1000})
        result = dict(levels=[replay([src],[level],query) for level in levels])
    else:
        if not query.second or query.second==query.version:
            raise ValueError("请选择两套不同的策略")
        other = load(lab,query.second)
        codes.update(other["codes"])
        first = money(query.capital*query.split/100)
        result = replay([src,other],[first,money(query.capital-first)],query)
        meta.update(first=result["curve"][0]["day"],last=result["curve"][-1]["day"])
    return dict(**meta, mode=query.mode,codes=sorted(codes),result=result)
