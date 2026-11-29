"""Observe fixed units of independent paper ledgers from their first common close."""

from collections import defaultdict
from datetime import date
from functools import lru_cache
import json
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field, model_validator

from finscope_market_data.financial_statistics import BENCHMARK, daily_sample
from finscope_market_data.risk_factors import close_cutoff, factor_report, market_factor
from .allocation_view import close_returns
from finscope_market_data.portfolio_statistics import PortfolioMoments
from finscope_market_data.forecast.trading_calendar import (
    consecutive_observed_sessions,
    next_session,
)
from . import account_risk
from .actions import apply_entitlements
from .engine import money, new_book, settle_fill


class Sleeve(BaseModel):
    version: int = Field(gt=0)
    bps: int = Field(gt=0, le=10000)


class Basket(BaseModel):
    mode: Literal["HISTORY", "FORWARD"]
    sleeves: list[Sleeve] = Field(min_length=2, max_length=4)
    day: date | None = None

    @model_validator(mode="after")
    def allocation(self):
        if sum(s.bps for s in self.sleeves) != 10000 or len(
            {s.version for s in self.sleeves}
        ) != len(self.sleeves):
            raise ValueError("请选择不同策略，期初权重合计应为 100%")
        return self


def catalog(lab):
    with lab.db() as db:
        rows = db.execute("""SELECT v.id, json_extract(v.spec,'$.rule.name') name,
            json_extract(v.spec,'$.rule.recipe.family') family, a.lifecycle account,
            (SELECT count(*) FROM paper_point p WHERE p.id=v.id AND substr(p.at,12,5)='15:00') forwardDays,
            (SELECT count(*) FROM json_each(v.history,'$.curve') p
             WHERE substr(json_extract(p.value,'$.at'),12,5)='15:00') historyDays
            FROM paper_version v LEFT JOIN paper_account a ON a.id=v.id ORDER BY v.id""")
        sources = [dict(r) for r in rows]
        saved = [
            dict(id=r["id"], **json.loads(r["definition"]))
            for r in db.execute("SELECT * FROM paper_strategy_basket ORDER BY id DESC")
        ]
        return dict(sources=sources, saved=saved)


def save(lab, query):
    definition = query.model_dump(exclude={"day"})
    definition["sleeves"].sort(key=lambda s: s["version"])
    encoded = json.dumps(definition, separators=(",", ":"))
    with lab.db() as db:
        db.execute("BEGIN IMMEDIATE")
        for s in query.sleeves:
            table = "paper_account" if query.mode == "FORWARD" else "paper_version"
            if not db.execute(
                f"SELECT 1 FROM {table} WHERE id=?", (s.version,)
            ).fetchone():
                raise HTTPException(422, "所选策略缺少对应账本")
        db.execute(
            "INSERT INTO paper_strategy_basket(definition) VALUES(?) ON CONFLICT DO NOTHING",
            (encoded,),
        )
        row = db.execute(
            "SELECT id FROM paper_strategy_basket WHERE definition=?", (encoded,)
        ).fetchone()
        return dict(id=row["id"], **definition)


def load_series(db, sleeve, mode):
    row = db.execute(
        """SELECT v.spec,v.history,a.book FROM paper_version v LEFT JOIN paper_account a
                        ON a.id=v.id WHERE v.id=?""",
        (sleeve.version,),
    ).fetchone()
    if not row:
        raise HTTPException(404, "策略版本不存在")
    spec = json.loads(row["spec"])
    if mode == "FORWARD" and not row["book"]:
        raise HTTPException(422, "所选策略尚未建立模拟账户")
    history = json.loads(row["history"]) if mode == "HISTORY" else {}
    ticks = (
        history.get("curve", [])
        if mode == "HISTORY"
        else (
            json.loads(p[0])
            for p in db.execute(
                "SELECT point FROM paper_point WHERE id=? ORDER BY at",
                (sleeve.version,),
            )
        )
    )
    closes, fees, missed = {}, defaultdict(float), defaultdict(int)
    ambiguous = set()
    for p in ticks:
        day = p["at"][:10]
        if p["at"][11:16] == "15:00" and p["equity"] > 0:
            if day in closes:
                ambiguous.add(day)
            closes[day] = p
        if mode == "FORWARD":
            fees[day] += sum(e["fee"] for e in p["events"] if e["action"] == "成交")
            missed[day] += p.get("missedBars", 0)
    for day in ambiguous:
        closes.pop(day)
    fills = [e for e in history.get("trades", []) if e["action"] == "成交"]
    verified = mode == "FORWARD" or (
        "trades" in history
        and len(fills) == history.get("fills")
        and abs(sum(e["fee"] for e in fills) - history["fees"]) < 0.011
    )
    for e in fills:
        fees[e["at"][:10]] += e["fee"]
    return dict(
        version=sleeve.version,
        name=spec["rule"]["name"],
        initial=sleeve.bps / 10000,
        closes=closes,
        fees=fees if verified else None,
        missed=missed,
        fills=fills,
        capital=spec["capital"],
        snapshots=history.get("classicSnapshots", []),
        book=json.loads(row["book"]) if row["book"] else {},
    )


@lru_cache(maxsize=24)
def frozen_marks(jobs, digest):
    bars = jobs.snapshot_payload(digest)["bars"]
    prices, actions = {}, []
    for code, series in bars.items():
        for row in series:
            if row[0][11:16] <= "15:00":
                prices.setdefault(row[0][:10], {})[code] = (row[0], row[4])
            if len(row) > 9 and row[9]:
                actions.append((row[0], code, row[9]))
    return prices, actions


def historical_holdings(lab, series, day):
    if series["fees"] is None or not series["snapshots"]:
        return None
    prices, events = {}, []
    try:
        for digest in series["snapshots"]:
            closes, actions = frozen_marks(lab.jobs, digest)
            for mark_day in sorted(d for d in closes if d <= day):
                prices.update(closes[mark_day])
            events.extend(
                (at, 0, code, actions_at)
                for at, code, actions_at in actions
                if at[:10] <= day
            )
    except (FileNotFoundError, ValueError):
        return None
    events.extend(
        (e["at"], 1, e["code"], e) for e in series["fills"] if e["at"][:10] <= day
    )
    book = new_book(series["capital"])
    for at, kind, code, payload in sorted(events, key=lambda e: (e[0], e[1])):
        if kind == 0:
            apply_entitlements(book, code, payload)
        else:
            book["anchors"][code] = 1
            settle_fill(
                book,
                code,
                payload["side"],
                at[:10],
                payload["quantity"],
                money(payload["price"] * payload["quantity"]),
                payload["fee"],
            )
    if not book["positions"].keys() <= prices.keys():
        return None
    values = {
        code: money(sum(q for _, q in p["lots"]) * prices[code][1])
        for code, p in book["positions"].items()
    }
    rights = book.get("dividendReceivable", 0)
    if abs(
        book["cash"] + sum(values.values()) + rights - series["closes"][day]["equity"]
    ) > 0.011 + 0.005 * len(values):
        return None
    stale = {c for c in values if prices[c][0][:16] != day + "T15:00"}
    return values, book["cash"], rights, stale


def look_through(lab, db, series, day, mode, scales, total):
    positions = defaultdict(dict)
    cash = rights = 0.0
    missing = []
    stale_codes = set()
    for s, scale in zip(series, scales):
        point = s["closes"][day]
        if mode == "FORWARD":
            values, _, due = account_risk.valuation(db, point, s["book"])
            ledger = (
                (values, point["cash"], due or 0, point.get("stale", []))
                if values is not None
                else None
            )
        else:
            ledger = historical_holdings(lab, s, day)
        if ledger is None:
            missing.append(s["version"])
            continue
        values, sleeve_cash, due, stale = ledger
        stale_codes.update(stale)
        cash += scale * sleeve_cash
        rights += scale * due
        for code, value in values.items():
            positions[code][str(s["version"])] = scale * value / total
    rows = [
        dict(code=c, weight=sum(parts.values()), parts=parts, stale=c in stale_codes)
        for c, parts in positions.items()
    ]
    return dict(
        day=day,
        missing=missing,
        cash=cash / total if not missing else None,
        receivable=rights / total if not missing else None,
        holdings=sorted(rows, key=lambda r: -r["weight"]) if not missing else [],
    )


def loss_window(curve, begin, end, series):
    start, stop = curve[begin], curve[end]
    base = start["nav"]
    return dict(
        start=start["day"],
        end=stop["day"],
        change=stop["nav"] / base - 1,
        contributions=[
            (b - a) * s["initial"] / base
            for a, b, s in zip(start["legs"], stop["legs"], series)
        ],
    )


def diagnostics(curve, series):
    peak = start = trough = 0
    worst = 0.0
    daily = []
    week = None
    streak = 0
    for i in range(1, len(curve)):
        p, prior = curve[i], curve[i - 1]
        if p["nav"] >= curve[peak]["nav"]:
            peak = i
        change = p["nav"] / curve[peak]["nav"] - 1
        if change < worst:
            worst, start, trough = change, peak, i
        if consecutive_observed_sessions(
            date.fromisoformat(prior["day"]), date.fromisoformat(p["day"])
        ):
            streak += 1
            daily.append([b / a - 1 for a, b in zip(prior["legs"], p["legs"])])
            if streak >= 5:
                candidate = loss_window(curve, i - 5, i, series)
                if week is None or candidate["change"] < week["change"]:
                    week = candidate
        else:
            streak = 0
    moments = PortfolioMoments(daily) if len(daily) >= 3 else None
    pairs = []
    for i in range(len(series)):
        for j in range(i):
            pairs.append(
                dict(
                    left=series[j]["version"],
                    right=series[i]["version"],
                    rho=moments.correlation(i, j) if moments is not None else None,
                    bothDown=sum(row[i] < 0 and row[j] < 0 for row in daily),
                )
            )
    return dict(
        drawdown=loss_window(curve, start, trough, series),
        week=week,
        dailySamples=len(daily),
        pairs=pairs,
    )


def observation_days(series):
    dates = [set(s["closes"]) for s in series]
    common = sorted(set.intersection(*dates))
    expected = set.union(*dates)
    if common:
        first, last = common[0], common[-1]
        expected = {d for d in expected if first <= d <= last}
        day = next_session(date.fromisoformat(first))
        while day and str(day) <= last:
            expected.add(str(day))
            day = next_session(day)
    return common, expected


def benchmark(lab, days):
    if not lab.index_store:
        return {}, {}
    count = (date.fromisoformat(days[-1]) - date.fromisoformat(days[0])).days + 2
    bars = lab.index_store.daily_history_as_of(BENCHMARK, days[-1], count)
    bars = [b for b in bars if b.volume > 0]
    prices = {str(b.trade_date): b.close for b in bars if b.close > 0 and b.is_complete}
    sample, _ = daily_sample(bars, date.fromisoformat(days[0]), date.fromisoformat(days[-1]), symbol=BENCHMARK)
    first = prices.get(days[0])
    levels = {d: prices[d] / first for d in days if d in prices} if first else {}
    return levels, sample


def analyze(lab, query):
    with lab.db() as db:
        db.execute("BEGIN")
        series = [load_series(db, sleeve, query.mode) for sleeve in query.sleeves]
        days, expected = observation_days(series)
        legs = [
            dict(
                version=s["version"],
                name=s["name"],
                initial=s["initial"],
                observed=len(s["closes"]),
                first=min(s["closes"], default=None),
                last=max(s["closes"], default=None),
                missing=sorted(expected - s["closes"].keys()),
            )
            for s in series
        ]
        result = dict(mode=query.mode, common=len(days), sleeves=legs, curve=[])
        if not days:
            return result
        selected = str(query.day) if query.day else days[-1]
        if selected not in days:
            raise HTTPException(422, "所选日期缺少共同收盘估值")
        scales = [s["initial"] / s["closes"][days[0]]["equity"] for s in series]
        market, index_returns = benchmark(lab, days)
        for day in days:
            ratios = [
                s["closes"][day]["equity"] / s["closes"][days[0]]["equity"]
                for s in series
            ]
            result["curve"].append(
                dict(
                    day=day,
                    legs=ratios,
                    nav=sum(r * s["initial"] for r, s in zip(ratios, series)),
                    benchmark=market.get(day),
                )
            )
        curve = result["curve"]
        closes = {date.fromisoformat(p["day"]): p["nav"] for p in curve}
        result["factorModel"] = factor_report(close_returns(closes, min(closes)), [market_factor(index_returns)],
                                             close_cutoff(max(closes)))
        last = curve[-1]
        for leg, s, scale, ratio in zip(legs, series, scales, last["legs"]):
            leg.update(
                final=s["initial"] * ratio / last["nav"],
                contribution=s["initial"] * (ratio - 1),
                feeRate=scale
                * sum(v for d, v in s["fees"].items() if days[0] < d <= days[-1])
                if s["fees"] is not None
                else None,
                missedBars=sum(
                    v for d, v in s["missed"].items() if days[0] < d <= days[-1]
                ),
            )
        result.update(diagnostics(curve, series))
        result["exposure"] = look_through(
            lab,
            db,
            series,
            selected,
            query.mode,
            scales,
            curve[days.index(selected)]["nav"],
        )
        return result
