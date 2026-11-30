"""Ex-post factor sensitivity of a frozen strategy to its own dated research universe."""

from collections import defaultdict
from datetime import date, datetime
from statistics import fmean, pstdev

from ..forecast.trading_calendar import consecutive_observed_sessions
from ..portfolio_statistics import common_return_days
from ..risk_factors import DailyFactorSeries, FactorReturn, factor_report


def analyze(source):
    frames, history = source["frames"], source["history"]
    closes, actions = {}, defaultdict(set)
    for at, bars in frames.items():
        for c, b in bars.items():
            if b.actions:
                actions[at[:10]].add(c)
        if at[11:16] == "15:00":
            closes[at[:10]] = {c: b.close for c, b in bars.items() if b.close > 0}
    days = sorted(closes)
    names = ("股票池等权", "池内动量", "池内低波")
    factors = [
        DailyFactorSeries(
            k,
            n,
            "1",
            "前一日研究池与冻结收盘价，五日排序，三分位等权",
            "RAW_RETURN" if i == 0 else "EXCESS_RETURN",
            {},
        )
        for i, (k, n) in enumerate(zip(("POOL_EQ", "POOL_MOM5", "POOL_LOWVOL5"), names))
    ]
    for i in range(6, len(days)):
        span = days[i - 6 : i + 1]
        if not all(
            consecutive_observed_sessions(date.fromisoformat(a), date.fromisoformat(b))
            for a, b in zip(span, span[1:])
        ):
            continue
        prior, day = span[-2:]
        pools = [
            r
            for r in history["universeTimeline"]
            if r["at"] <= prior + "T15:00:00+08:00"
        ]
        if not pools:
            continue
        ranked = []
        for c in max(pools, key=lambda r: r["at"])["codes"]:
            if any(c not in closes[t] or c in actions[t] for t in span[:-1]):
                continue
            prices = [closes[t][c] for t in span[:-1]]
            ranked.append(
                (
                    c,
                    prices[-1] / prices[0] - 1,
                    -pstdev(b / a - 1 for a, b in zip(prices, prices[1:])),
                )
            )
        if len(ranked) < 6:
            continue
        n = len(ranked) // 3

        def forward(group):
            if any(c not in closes[day] or c in actions[day] for c, _, _ in group):
                return None
            return fmean(closes[day][c] / closes[prior][c] - 1 for c, _, _ in group)

        values = [forward(ranked)]
        for idx in (1, 2):
            ordered = sorted(ranked, key=lambda r: (r[idx], r[0]))
            high, low = forward(ordered[-n:]), forward(ordered[:n])
            values.append(high - low if high is not None and low is not None else None)
        for factor, v in zip(factors, values):
            if v is not None:
                factor.observations[date.fromisoformat(day)] = FactorReturn(
                    date.fromisoformat(prior),
                    v,
                    datetime.fromisoformat(day + "T15:00:00+08:00"),
                )
    nav = [
        (date.fromisoformat(t["at"][:10]), t["equity"])
        for t in history["curve"]
        if t["at"][11:16] == "15:00"
    ]
    subject = {
        b: (a, v / u - 1)
        for (a, u), (b, v) in zip(nav, nav[1:])
        if u > 0 and consecutive_observed_sessions(a, b)
    }
    model = factor_report(subject, factors, datetime.fromisoformat(max(frames)))
    parts = []
    if model["risk"]:
        dates = common_return_days(
            subject,
            *[
                {d: (v.prior, v.value) for d, v in f.observations.items()}
                for f in factors
            ],
        )
        for f, column in zip(factors, model["factors"]):
            parts.append(
                dict(
                    label=f.name,
                    value=column["beta"] * sum(f.observations[d].value for d in dates),
                )
            )
        total = sum(subject[d][1] for d in dates)
        parts.append(
            dict(label="截距与残差", value=total - sum(p["value"] for p in parts))
        )
    return dict(model=model, parts=parts)
