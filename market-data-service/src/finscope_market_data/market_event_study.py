"""Market-adjusted returns around recorded market events and dated corporate releases."""
import json
from datetime import date, datetime
from statistics import fmean
from functools import lru_cache
import numpy as np

from .discovery.daily_matrix import local
from .forecast.trading_calendar import next_session
from .research_panel import stock_key, valid_bar
from .forecast.trading_calendar import previous_session


def market_events(directory, panel, kind, covered):
    available = set(panel.dates)
    for path in sorted(directory.glob("????-??-??.json")):
        day = path.stem
        if day not in available:
            continue
        archive = json.loads(path.read_bytes())
        if (archive.get("status") != "COMPLETE" or archive.get("as_of_date") != day
                or local(datetime.fromisoformat(archive["retrieved_at"])) > panel.cutoff):
            continue
        covered.add(day)
        seen = set()
        for row in archive["members"]:
            if kind in row["sources"] and row["code"] not in seen:
                seen.add(row["code"])
                yield day, row


def earnings_events(panel, direction, covered):
    seen = set()
    valid = set(panel.dates)
    for record in panel.fundamentals.versions:
        identity = record["code"], record["period"]
        if identity in seen:
            continue
        seen.add(identity)
        reaction = next_session(date.fromisoformat(record["notice"]))
        if reaction is None or str(reaction) not in valid:
            continue
        day = str(reaction)
        covered.add(day)
        # A later restatement cannot classify the original announcement.
        known = record["effective"] < day + "T09:30:00"
        profit = record["profit"] if known else None
        if direction == "GROWTH" and (profit is None or profit <= 0):
            continue
        if direction == "DECLINE" and (profit is None or profit >= 0):
            continue
        yield day, dict(name=record["name"], code=record["code"], period=record["period"],
                        notice=record["notice"], profit=profit)


def fit_market_model(panel, key, start):
    prices = getattr(panel, "eventPrices", None)
    samples = []
    if prices:
        security, market = prices.get(key, {}), prices.get(panel.benchmark, {})
        end = previous_session(date.fromisoformat(start))
        for _ in range(60):
            if not end:
                break
            prior = previous_session(end)
            if not prior:
                break
            a, b, x, y = security.get(str(prior)), security.get(str(end)), market.get(str(prior)), market.get(str(end))
            if valid_bar(a,False) and valid_bar(b,False) and valid_bar(x,True) and valid_bar(y,True) and x[2] == y[2]:
                samples.append((b[1]/a[1]-1, y[1]/x[1]-1))
            end = prior
    else:
        sec, market = panel.returns.get(key,{}), panel.returns.get(panel.benchmark,{})
        samples = [(sec[d],market[d]) for d in sorted(market.keys() & sec.keys()) if d < start][-60:]
    if len(samples) < 20:
        return None
    y, x = np.asarray(samples).T
    if x.std() < 1e-10:
        return None
    beta, alpha = np.linalg.lstsq(np.column_stack([x,np.ones(len(x))]), y, rcond=None)[0]
    return dict(alpha=float(alpha), beta=float(beta), samples=len(x))


def analyze_events(directory, panel, kind, radius, earnings="ALL"):
    positions = {day: i for i, day in enumerate(panel.dates)}
    observations, covered = [], set()
    eligible = 0
    benchmark = panel.returns.get(panel.benchmark, {})
    @lru_cache(maxsize=128)
    def industries(prior):
        history = getattr(panel, "fundamentals", None)
        return history.industries(prior) if hasattr(history, "industries") else {}
    @lru_cache(maxsize=256)
    def regime_at(day):
        end = previous_session(date.fromisoformat(day))
        data = (getattr(panel, "eventPrices", None) or {}).get(panel.benchmark, {})
        growth = 1.
        for _ in range(20):
            prior = previous_session(end) if end else None
            if not prior:
                return None
            first, last = data.get(str(prior)), data.get(str(end))
            if valid_bar(first,True) and valid_bar(last,True) and first[2] == last[2]:
                growth *= last[1]/first[1]
            elif str(end) in benchmark and panel.aligned.get(str(end)) == str(prior):
                growth *= 1+benchmark[str(end)]
            else:
                return None
            end = prior
        return "上涨" if growth >= 1 else "下跌"
    events = earnings_events(panel, earnings, covered) if kind == "EARNINGS" else market_events(directory, panel, kind, covered)
    for day, row in events:
        key = stock_key(row["code"])
        membership = panel.memberships.get(day)
        if not membership or key not in membership[2]:
            continue
        eligible += 1
        i = positions[day]
        window = panel.dates[max(0, i - radius):i + radius + 1]
        prices = panel.returns.get(key, {})
        if (len(window) != 2 * radius + 1 or any(d not in prices or d not in benchmark for d in window)
                or any(panel.aligned.get(right) != left for left, right in zip(window, window[1:]))):
            continue
        abnormal = [prices[d] - benchmark[d] for d in window]
        prior = panel.aligned.get(day)
        sector = industries(prior).get(row["code"]) if prior else None
        regime = regime_at(day)
        fit = fit_market_model(panel,key,window[0])
        modeled = [prices[d]-fit["alpha"]-fit["beta"]*benchmark[d] for d in window] if fit else None
        detail = {k: row[k] for k in ("period", "notice", "profit") if k in row}
        observations.append(dict(day=day, code=row["code"], name=row.get("name") or membership[2][key]["name"],
                                 ar=abnormal, car=sum(abnormal), industry=sector, regime=regime, marketFit=fit, modelAR=modeled, **detail))
    curve = []
    cumulative = 0.
    if observations:
        for i, offset in enumerate(range(-radius, radius + 1)):
            average = fmean(row["ar"][i] for row in observations)
            cumulative += average
            curve.append(dict(offset=offset, aar=average, caar=cumulative))
    return dict(covered=sorted(covered), eligible=eligible, curve=curve, observations=sorted(observations, key=lambda r: r["day"]))
