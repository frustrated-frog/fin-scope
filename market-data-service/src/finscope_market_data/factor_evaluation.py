"""Cross-sectional factor preparation and aligned return diagnostics."""
import numpy as np
import pandas as pd

from .financial_statistics import pearson


def scores(frame, key, method):
    sample = frame[key].dropna()
    if method == "RAW" or sample.empty:
        return sample
    if method == "NEUTRAL":
        eligible = frame.loc[sample.index]
        eligible = eligible[eligible.industry.notna() & (eligible.cap > 0)]
        industries = eligible.industry
        eligible = eligible[industries.groupby(industries).transform("size") >= 2]
        sample = sample.loc[eligible.index]
        if sample.empty:
            return sample
    lo, hi = sample.quantile([.01, .99])
    sample = sample.clip(lo, hi)
    if method == "NEUTRAL":
        # Frisch–Waugh–Lovell residuals for industry intercepts plus log market cap.
        industries = eligible.industry
        sample = sample - sample.groupby(industries).transform("mean")
        size = np.log(eligible.cap)
        size -= size.groupby(industries).transform("mean")
        if size.dot(size) > 1e-12:
            sample -= size * (size.dot(sample) / size.dot(size))
    scale = sample.std(ddof=0)
    if not np.isfinite(scale) or scale <= max(1e-12, sample.abs().max()*1e-12):
        return sample.iloc[:0]
    return (sample - sample.mean()) / scale


def turnover(current, previous):
    if not previous or not current:
        return None
    shared = len(current & previous)
    return 1. - shared / max(len(current), len(previous))


def industry_percentiles(values, industries):
    groups = values.groupby(industries)
    return groups.rank(pct=True).where((groups.transform("size") >= 3) & (groups.transform("nunique") > 1))


def information(scores_by_stock, returns, horizon, industries=None):
    x = scores_by_stock
    if industries is not None:
        x = industry_percentiles(x, industries)
    y = pd.Series({key: r[horizon] for key, r in returns.items() if horizon in r}, dtype=float)
    paired = pd.concat([x.rename("score"), y.rename("outcome")], axis=1).dropna()
    a, b = paired.score, paired.outcome
    return dict(ic=pearson(a, b), rankIc=pearson(a.rank(), b.rank()), n=len(a))


class FactorDiagnostics:
    def __init__(self, keys):
        self.keys = keys
        self.rho = np.zeros((len(keys), len(keys)))
        self.days = np.zeros_like(self.rho, dtype=int)
        self.decay = {h: [] for h in (1, 5, 20)}
        self.timeline = []
        self.last = None
        self.holdings = {}
        self.nav = [1., 1., 1.]

    def unavailable(self, day):
        missing = [None, None, None]
        self.timeline.append(dict(day=day, ic=None, rankIc=None, pairedStocks=0,
                                  spread=None, groups=missing, n=[0, 0, 0], nav=missing, turnover=missing))
        self.last, self.holdings = None, {}
        self.nav = [1., 1., 1.]

    def add(self, day, prior, frame, values, ranks, returns, query, legs_by_horizon, market):
        matrix = frame[self.keys].corr(method="spearman", min_periods=3).to_numpy()
        self.days += np.isfinite(matrix)
        self.rho += np.nan_to_num(matrix)
        by_horizon = {}
        for h in self.decay:
            info = information(values, returns, h, frame.industry if query.ranking == "INDUSTRY" else None)
            legs = legs_by_horizon[h]
            means = [float(np.mean(group)) if group else None for group in legs]
            spread = means[2]-means[0] if means[0] is not None and means[2] is not None else None
            by_horizon[h] = dict(
                ic=info["ic"], rankIc=info["rankIc"], pairedStocks=info["n"],
                spread=spread, groups=means, n=[len(v) for v in legs])
            self.decay[h].append(by_horizon[h])
        members = {i: {k for k, bucket in ranks.items() if bucket == i} for i in range(3)}
        turns = [turnover(members[i], self.holdings.get(i)) if self.last == prior else None for i in members]
        nav = []
        for i, ret in enumerate(by_horizon[1]["groups"]):
            if ret is None or 1 not in market:
                nav.append(None)
                self.nav[i] = 1.
            else:
                if self.last != prior:
                    self.nav[i] = 1.
                self.nav[i] *= 1 + ret + market[1]
                nav.append(float(self.nav[i]))
        self.timeline.append(dict(day=day, **by_horizon[query.horizon], nav=nav, turnover=turns))
        self.last, self.holdings = day, members

    def result(self):
        decay = []
        for horizon, rows in self.decay.items():
            row = dict(horizon=horizon)
            for key in ("ic", "rankIc", "spread"):
                valid = [r[key] for r in rows if r[key] is not None]
                row[key] = float(np.mean(valid)) if valid else None
                row[key + "Days"] = len(valid)
            decay.append(row)
        correlation = [[dict(rho=self.rho[i,j]/n if n else None, n=int(n)) for j,n in enumerate(counts)]
                       for i,counts in enumerate(self.days)]
        return dict(timeline=self.timeline, decay=decay, correlations=correlation)
