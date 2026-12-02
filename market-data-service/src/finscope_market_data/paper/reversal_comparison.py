"""A06 portfolio comparison and within-session attribution over frozen development/holdout dates."""

from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from statistics import fmean
from .alpha_daily import get, save, ZONE
from .alpha_trials import START, SPLIT, END, Panel, lot
from .alpha_research_accounts import inputs, FrozenNews, historical, RISK_STOP
from .engine import new_book
from .opportunity_runtime import simulate_bar, nav
from .opportunity_study import FILE
from .releases.entry_v2 import exit_reason
from .releases.manifest import verify, verify_v2


class Sessions:
    def __init__(self, root):
        self.root = root
        self.cache = {}

    def days(self, code):
        if code not in self.cache:
            self.cache[code] = get(self.root / "reversal-bars" / (code + ".json"), {})
        return self.cache[code]

    def bars(self, code, day):
        return {
            t: SimpleNamespace(
                observed_at=datetime.fromisoformat(day + "T" + t).replace(tzinfo=ZONE),
                open=o,
                high=h,
                low=l,
                close=c,
                volume=v,
            )
            for t, o, h, l, c, v in self.days(code).get(day, [])
        }


class FrozenTape:
    def __init__(self, root, sessions, start, end):
        self.sessions = sessions
        self.root = root
        self.suffix = "-" + start + "-" + end + ".json"
        self.cache = {}

    def point(self, c, d):
        if c not in self.cache:
            self.cache[c] = get(self.root / "alpha-raw-open" / (c + self.suffix), {})
        return self.cache[c].get(d, {})

    def close(self, c, d):
        point = self.point(c, d).get("close")
        if point:
            return point
        minutes = self.sessions.days(c).get(d, [])
        return minutes[-1][4] if minutes and minutes[-1][0] == "15:00" else None

    def first(self, c, d):
        p = self.point(c, d).get("first")
        if p:
            return SimpleNamespace(**p)
        return self.sessions.bars(c, d).get("09:35")


def timed_exit(max_age):
    """Research control retaining the common downside and invalidation exits."""

    def rule(family, age, gain, invalid=False):
        if invalid or gain <= -0.06:
            return exit_reason(family, age, gain, invalid)
        return "固定到期" if age >= max_age else None

    return rule


def replay(panel, raw, sessions, days, study, capital, exit_rule=exit_reason):
    state = dict(
        book=new_book(capital), pending=[], events=[], curve=[], riskHalt=False
    )
    peak = capital
    dd = 0
    missing = set()
    changes = set()
    expected = 0
    base = panel.index[panel.days[panel.days.index(days[0]) - 1]]["close"]
    for day in days:
        prev = panel.days[panel.days.index(day) - 1]
        book = state["book"]
        rows = []
        for r in sorted(study.get(day, []), key=lambda x: (-x["score"], x["code"]))[
            :12
        ]:
            c = r["code"]
            rows.append(
                dict(
                    code=c,
                    name=r["name"],
                    score=r["score"],
                    sector=r["features"]["sector"],
                    price=raw.close(c, prev),
                    lot=lot(c),
                )
            )
        frame = dict(created=prev + "T17:00:00+08:00", asOf=prev, rows=rows)
        codes = (
            set(book["positions"])
            | {r["code"] for r in rows}
            | {o["code"] for o in state["pending"]}
        )
        prices = {c: sessions.bars(c, day) for c in codes}
        for c in book["positions"]:
            a, b = panel.prices[prev].get(c), panel.prices[day].get(c)
            x, y = raw.close(c, prev), raw.close(c, day)
            if a and b and x and y and abs((b.close / a.close) / (y / x) - 1) > 0.003:
                changes.add((c, day))
        observed = defaultdict(list)
        for c in codes:
            expected += 1
            if len(prices[c]) != 48 and c in panel.prices[day]:
                missing.add((day, c))
        for t in sorted({t for seq in prices.values() for t in seq}):
            for c, seq in prices.items():
                if t in seq:
                    observed[c].append(seq[t])
            # One second after the completed bar. Earliest simulated execution is a subsequent bar open.
            now = datetime.fromisoformat(day + "T" + t).replace(
                tzinfo=ZONE
            ) + timedelta(seconds=1)
            simulate_bar("A06", state, frame, observed, now, None, exit_rule=exit_rule)
        for c, pos in book["positions"].items():
            price = raw.close(c, day)
            if price:
                pos["mark"] = price
            else:
                missing.add((day, c))
        equity = nav(book)
        peak = max(peak, equity)
        dd = max(dd, 1 - equity / peak)
        state["riskHalt"] = state["riskHalt"] or dd >= 0.10
        state["curve"].append(
            dict(
                day=day,
                net=equity / capital - 1,
                index=panel.index[day]["close"] / base - 1,
                weight=1 - book["cash"] / equity,
            )
        )
    return dict(
        key="v2",
        capital=capital,
        net=state["curve"][-1]["net"],
        dd=dd,
        fees=book["fees"],
        fills=book["fills"],
        open=len(book["positions"]),
        curve=state["curve"],
        orders=state["events"],
        excess=state["curve"][-1]["net"] - state["curve"][-1]["index"],
        coverage=expected,
        missing=len(missing),
        corporate=len(changes),
        pending=len(state["pending"]),
    )


BUCKETS = ("隔夜", "开盘至10时", "10时至午休", "午后至14时30分", "尾盘")


def trading_hours(result, tape, sessions):
    """Reconcile mark-to-market equity across actual fills and four intraday close boundaries."""
    shares = Counter()
    capital = result["capital"]
    cash = capital
    prior = capital
    parts = [0.0] * 5
    missing = []
    for row in result["curve"]:
        d = row["day"]
        events = [
            o
            for o in result["orders"]
            if o["action"] == "成交" and o["available"][:10] == d
        ]
        clocks = ["09:30", "10:00", "11:30", "14:30", "15:00"]
        ref = prior
        for idx, t in enumerate(clocks):
            subfees = 0.0
            if idx:
                for o in events:
                    ended = (o.get("at") or d + "T09:35")[11:16]
                    if clocks[idx - 1] < ended <= t:
                        n = o["quantity"] * (1 if o["side"] == "BUY" else -1)
                        shares[o["code"]] += n
                        cash -= n * o["price"] + o["fee"]
                        subfees += o["fee"]
            val = cash
            for c, n in shares.items():
                if not n:
                    continue
                minute = next(
                    (b for b in sessions.days(c).get(d, []) if b[0] == t), None
                )
                if idx == 0:
                    first = tape.first(c, d)
                    price = first.open if first else None
                elif idx == 4:
                    price = tape.close(c, d)
                else:
                    price = minute[4] if minute else None
                if price is None:
                    missing.append((d, c, t))
                    val = None
                    break
                val += n * price
            if ref is not None and val is not None:
                parts[idx] += (val - ref + subfees) / capital
            ref = val
        prior = capital * (1 + row["net"])
    residual = result["net"] - (sum(parts) - result["fees"] / capital)
    return dict(
        buckets=dict(zip(BUCKETS, parts)) if not missing else {},
        missing=len(missing),
        residual=residual if not missing else None,
        complete=not missing and abs(residual) < 0.00005,
    )


def run(root):
    verify()
    digest = verify_v2()
    study = get(root / FILE)
    panel = Panel(root, END)
    sessions = Sessions(root)
    raw = FrozenTape(root, sessions, panel.days[panel.days.index(START) - 1], END)
    source = Path(get(root / "alpha-news-source.json")["path"])
    news = FrozenNews(root, source, panel.days[panel.days.index(START) - 6], END)
    ranks, weak, _ = inputs(root, panel, news)
    rows = defaultdict(list)
    for row in study["rows"]:
        rows[row["day"]].append(row)
    batches = []
    audit = {}
    exits = []
    expected = get(root / "alpha-policy-history-v1.json")["results"]
    for phase, rng in (
        ("开发", [d for d in panel.groups if d < SPLIT]),
        ("检验", [d for d in panel.groups if d >= SPLIT]),
    ):
        v1 = historical(
            panel,
            raw,
            rng,
            ranks["rev2"],
            "rev2",
            10000,
            2,
            RISK_STOP,
            weak["rev2"],
            halt_at=0.10,
        )
        older = next(r for r in expected[phase] if r["key"] == "rev2")
        if v1["curve"] != older["curve"] or v1["fees"] != older["fees"]:
            raise ValueError("原账户历史结果未复现")
        v2 = replay(panel, raw, sessions, rng, rows, 10000)
        for label, result in (
            (
                "次日首个可卖窗口",
                replay(panel, raw, sessions, rng, rows, 10000, timed_exit(1)),
            ),
            ("固定三日", replay(panel, raw, sessions, rng, rows, 10000, timed_exit(3))),
            ("动态止盈、最长三日", v2),
        ):
            exits.append(
                dict(
                    phase=phase,
                    label=label,
                    **{
                        k: result[k]
                        for k in ("net", "dd", "fees", "fills", "missing", "corporate")
                    },
                )
            )
            audit[phase + label] = result["orders"]
        for version, r in (("V1", v1), ("V2", v2)):
            timing = trading_hours(r, raw, sessions)
            batches.append(
                {
                    k: r[k]
                    for k in (
                        "capital",
                        "net",
                        "excess",
                        "dd",
                        "fees",
                        "fills",
                        "open",
                        "curve",
                    )
                }
                | dict(
                    version=version,
                    phase=phase,
                    start=rng[0],
                    end=rng[-1],
                    days=len(rng),
                    timing=timing,
                    missing=r.get("missing", r.get("stale", 0)),
                    corporate=r.get(
                        "corporate",
                        r.get("issues", {}).get("持仓跨疑似除权息日，未计公司行动", 0),
                    ),
                )
            )
            audit[phase + version] = r["orders"]
    save(root / "reversal-order-replay.json", audit)
    save(
        root / "reversal-comparison.json",
        dict(digest=digest, batches=batches, exits=exits),
    )
    print(
        [
            (
                r["phase"],
                r["version"],
                round(r["net"] * 100, 3),
                r["missing"],
                r["corporate"],
                r["timing"]["complete"],
            )
            for r in batches
        ],
        flush=True,
    )


if __name__ == "__main__":
    run(Path("data"))
