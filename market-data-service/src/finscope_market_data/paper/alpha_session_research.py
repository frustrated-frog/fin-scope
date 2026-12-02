"""Walk-forward cross-sectional diagnostics. Standardized signal returns, not backtested account NAV."""

from collections import defaultdict
from pathlib import Path
from statistics import fmean
import numpy as np
from .alpha_daily import get, save
from .alpha_trials import Panel, END, SPLIT
from .opportunity_study import FILE
from .reversal_comparison import Sessions


def rank(v):
    u, inv, n = np.unique(v, return_inverse=True, return_counts=True)
    return (np.cumsum(n) - (n - 1) / 2)[inv]


def ic(x, y):
    if len(x) < 3 or len(set(x)) < 2 or len(set(y)) < 2:
        return None
    return float(np.corrcoef(rank(x), rank(y))[0, 1])


def summarize(v):
    return fmean(v) if v else None


def reversal(panel, root):
    rows = get(root / FILE)["rows"]
    tape = Sessions(root)
    factors = []
    experiments = []
    for phase, start, end in (
        ("开发", min(panel.groups), SPLIT),
        ("检验", SPLIT, "9999"),
    ):
        sample = [
            r
            for r in rows
            if start <= r["day"] < end
            and (o := r["results"].get("open/3"))
            and o["mature"] < end
        ]
        daily = defaultdict(list)
        for r in sample:
            daily[r["day"]].append(r)
        for label, k in (
            ("冲击日跌幅", "shock"),
            ("已反弹幅度", "rebound"),
            ("波动率", "risk"),
            ("行业上涨占比", "breadth"),
            ("量比", "amountRatio"),
            ("V2 综合评分", "score"),
        ):
            ics = []
            spreads = []
            for batch in daily.values():
                values = [
                    (
                        b["score"]
                        if k == "score"
                        else b["features"][k] * (-1 if k == "shock" else 1),
                        b["results"]["open/3"]["net"],
                    )
                    for b in batch
                ]
                value = ic([x for x, _ in values], [y for _, y in values])
                if value is not None:
                    ics.append(value)
                    a = sorted(values)
                    n = max(1, len(a) // 3)
                    spreads.append(
                        fmean(v for _, v in a[-n:]) - fmean(v for _, v in a[:n])
                    )
            factors.append(
                dict(
                    phase=phase,
                    label=label,
                    days=len(ics),
                    ic=summarize(ics),
                    spread=summarize(spreads),
                    candidates=len(sample),
                )
            )
        for mode in ("缩量回踩", "放量突破", "开盘"):
            by_exit = defaultdict(list)
            for r in sample:
                d, c = r["day"], r["code"]
                i = panel.days.index(d)
                hist = tape.days(c)
                seq = hist.get(d, [])
                if len(seq) != 48:
                    continue
                prev = hist.get(panel.days[i - 1], [])
                if not prev:
                    continue
                entry = seq[0][1] if mode == "开盘" else None
                if entry is None:
                    for j, b in enumerate(seq[:13]):
                        # Volume compared to the same complete bar of preceding sessions.
                        vols = [
                            s[j][5]
                            for past in panel.days[max(0, i - 6) : i]
                            if len(s := hist.get(past, [])) == 48 and s[j][0] == b[0]
                        ]
                        if len(vols) < 3 or seq[0][1] > prev[-1][4] * 1.035:
                            continue
                        threshold = prev[-1][4] * 0.995
                        ok = (
                            (b[3] <= threshold <= b[4] and b[5] < fmean(vols))
                            if mode == "缩量回踩"
                            else (
                                j >= 1
                                and b[4] > max(x[2] for x in seq[:j])
                                and b[5] > 1.2 * fmean(vols)
                            )
                        )
                        if ok:
                            # Decision after the bar closes, allow one full intervening bar.
                            entry = seq[j + 2][1]
                            break
                if entry is None:
                    continue
                prev_close = panel.prices[panel.days[i - 1]][c].close
                adjust = panel.prices[d][c].open / seq[0][1]
                adjusted_entry = entry * adjust
                if prev_close <= 0:
                    continue
                for n, name in ((1, "次日开盘"), (3, "三日到期")):
                    dest = panel.prices[panel.days[i + n]].get(c)
                    if dest:
                        realized = dest.open / adjusted_entry - 1 - 0.0045
                        paired = dest.open / panel.prices[d][c].open - 1 - 0.0045
                        by_exit[name].append((realized, paired))
            for name, v in by_exit.items():
                experiments.append(
                    dict(
                        phase=phase,
                        mode=mode,
                        exit=name,
                        n=len(v),
                        net=fmean(x for x, y in v),
                        baseline=fmean(y for x, y in v),
                    )
                )
    return factors, experiments


def residual_signal(returns, market):
    # OLS on earlier 15 days, score residual returns on the following five.
    n = len(returns)
    if n < 5:
        return None
    peers = (returns.sum(axis=0) - returns) / (n - 1)
    x = np.broadcast_to(market, (n, 20))
    y = returns[:, :15]
    mx = x[:, :15] - x[:, :15].mean(axis=1, keepdims=True)
    sx = peers[:, :15] - peers[:, :15].mean(axis=1, keepdims=True)
    yc = y - y.mean(axis=1, keepdims=True)
    a = (mx * mx).sum(1)
    b = (mx * sx).sum(1)
    e = (sx * sx).sum(1)
    det = a * e - b * b
    valid = det > 1e-12
    by = np.divide(
        (mx * yc).sum(1) * e - (sx * yc).sum(1) * b,
        det,
        out=np.zeros_like(det),
        where=valid,
    )
    sy = np.divide(
        (sx * yc).sum(1) * a - (mx * yc).sum(1) * b,
        det,
        out=np.zeros_like(det),
        where=valid,
    )
    intercept = y.mean(1) - by * x[:, :15].mean(1) - sy * peers[:, :15].mean(1)
    values = (
        returns[:, 15:]
        - (intercept[:, None] + by[:, None] * x[:, 15:] + sy[:, None] * peers[:, 15:])
    ).sum(1)
    return np.where(valid, values, np.nan)


def new_families(panel):
    raw = defaultdict(list)
    for d, gs in panel.groups.items():
        i = panel.days.index(d)
        if i + 1 >= len(panel.days) or d < SPLIT <= panel.days[i + 1]:
            continue
        previous = panel.days[i - 21 : i]
        later = panel.days[i + 1]
        m = np.array([panel.index[t]["close"] for t in previous])
        market = m[1:] / m[:-1] - 1
        scores = defaultdict(dict)
        for _, sector, _, members in gs:
            codes = [r[0] for r in members]
            close = np.array(
                [[panel.prices[t][c].close for t in previous] for c in codes]
            )
            opened = np.array(
                [[panel.prices[t][c].open for t in previous[-10:]] for c in codes]
            )
            resid = residual_signal(close[:, 1:] / close[:, :-1] - 1, market)
            if resid is None:
                continue
            daypart = np.log(close[:, -10:] / opened).mean(1)
            night = np.log(opened / close[:, -11:-1]).mean(1)
            for c, r, s in zip(codes, resid, daypart - np.abs(np.minimum(night, 0))):
                if np.isfinite(r):
                    scores["A08"][c] = float(r)
                scores["A11"][c] = float(s)
        for key, s in scores.items():
            if not s:
                continue
            chosen = sorted(s, key=lambda c: (-s[c], c))[:3]

            def ret(c):
                a, b = panel.prices[d].get(c), panel.prices[later].get(c)
                if not a or not b:
                    return None
                return (a.close / a.open - 1, (b.open - a.close) / a.open)

            members = [ret(c) for c in s]
            obs = [x for c in chosen if (x := ret(c)) is not None]
            field = [sum(x) for x in members if x is not None]
            if obs and field:
                raw[key].append(
                    dict(
                        day=d,
                        phase="开发" if d < SPLIT else "检验",
                        n=len(s),
                        selected=len(chosen),
                        priced=len(obs),
                        codes=chosen,
                        daypart=fmean(v[0] for v in obs),
                        night=fmean(v[1] for v in obs),
                        net=fmean(sum(v) for v in obs) - 0.0045,
                        excess=fmean(sum(v) for v in obs) - fmean(field),
                    )
                )
    out = []
    for key, rows in raw.items():
        for phase in ("开发", "检验"):
            subset = [r for r in rows if r["phase"] == phase]
            if subset:
                out.append(
                    dict(
                        key=key,
                        phase=phase,
                        days=len(subset),
                        priced=sum(r["priced"] for r in subset),
                        selected=sum(r["selected"] for r in subset),
                        **{
                            k: fmean(r[k] for r in subset)
                            for k in ("daypart", "night", "net", "excess")
                        },
                    )
                )
    return out, raw


def run(root):
    panel = Panel(root, END)
    factors, entries = reversal(panel, root)
    families, selections = new_families(panel)
    save(root / "alpha-session-signals.json", selections)
    save(
        root / "alpha-session-research.json",
        dict(factors=factors, entries=entries, families=families),
    )


if __name__ == "__main__":
    run(Path("data"))
