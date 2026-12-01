"""Two-pass daily risk premia and size-conditional tercile portfolios."""
from statistics import fmean

import numpy as np

from .factor_horizons import buckets
from .pricing_factors import KEYS, formation

SORTS = {"value": ("pb", -1), "profit": ("roe", 1), "momentum": ("relative_momentum_20", 1),
         "lowVol": ("volatility_20", -1)}


def standard_design(x):
    scale = x.std(axis=0)
    if np.any(scale < 1e-10):
        return None
    design = np.column_stack([np.ones(len(x)), (x-x.mean(axis=0))/scale])
    if np.linalg.cond(design) > 1e8:
        return None
    return design, scale


def daily_premia(x, history, current):
    # history and the day's excess returns are aligned on the SAME securities.
    valid = np.all(np.isfinite(history), axis=0) & np.isfinite(current)
    n = int(valid.sum())
    if n <= len(KEYS)+1 or not np.isfinite(x).all():
        return n, None
    first = standard_design(x)
    if first is None:
        return n, None
    design, scale = first
    coeff = np.linalg.lstsq(design, history[:,valid], rcond=None)[0]
    beta = (coeff[1:]/scale[:,None]).T
    second = standard_design(beta)
    if second is None:
        return n, None
    design, scale = second
    prices = np.linalg.lstsq(design,current[valid],rcond=None)[0][1:] / scale
    return n, dict(zip(KEYS, prices.tolist()))


def conditional_sort(frame, realized):
    size = frame["cap"].dropna()
    groups = buckets(list(size[size>0].items()))
    result = {}
    for key,(field,sign) in SORTS.items():
        cells = []
        for s in range(3):
            values = frame.loc[[k for k,g in groups.items() if g==s],field].dropna()
            if field == "pb":
                values = values[values>0]
            ranks = buckets(list((values*sign).items()))
            cells.append([[realized[k] for k,g in ranks.items() if g==rank and k in realized] for rank in range(3)])
        result[key] = cells
    return result


def summarize_premia(daily):
    result = {}
    for k in KEYS:
        values = np.array([r["prices"][k] if r["prices"] else np.nan for r in daily])
        valid = np.isfinite(values)
        n = int(valid.sum())
        mean = float(values[valid].mean()) if n else None
        se = None
        if n >= 5:
            u = np.where(valid, values-mean, 0.)
            lag = min(5, n-1)
            v = u@u
            for h in range(1,lag+1):
                v += 2*(1-h/(lag+1))*(u[h:]@u[:-h])
            se = float(np.sqrt(max(0.,v))/n)
        result[k] = dict(mean=mean, n=n, se=se, t=mean/se if se and se>1e-14 else None)
    return result


def study(panel, curve, query, rf):
    keys = list(panel.features.keys)
    lookup = {k:j for j,k in enumerate(keys)}
    dates = [s[0] for s in panel.slices]
    f = np.array([[r["values"][k] for k in KEYS] for r in curve], dtype=float)
    returns = np.full((len(curve), len(keys)), np.nan)
    indices = {r["day"]:i for i,r in enumerate(curve)}
    for k,j in lookup.items():
        for d,v in panel.returns.get(k,{}).items():
            if d in indices:
                returns[indices[d], j] = v
    window = query.window
    daily, sorts = [], {k:[] for k in SORTS}
    rolling = query.universe == "VALUATION" and query.poolDay is None
    start = str(query.start)
    for i,r in enumerate(curve):
        if r["day"] < start:
            continue
        result = dict(day=r["day"],n=0,prices=None)
        daily.append(result)
        sample = formation(panel,r["prior"],dates,rolling)
        if sample is None:
            continue
        _,_,members,frame = sample
        at = returns[i]
        realized = {k:at[lookup[k]] for k in frame.index if np.isfinite(at[lookup[k]])}
        cells = conditional_sort(frame,realized)
        for k,groups in cells.items():
            sorts[k].append([[fmean(cell) if cell else None for cell in group] for group in groups])
        if i < window or any(curve[j]["prior"] != curve[j-1]["day"] for j in range(i-window+1,i+1)):
            continue
        selected = [lookup[k] for k in members if k in lookup]
        n, prices = daily_premia(f[i-window:i], returns[i-window:i,selected]-rf, at[selected]-rf)
        result.update(n=n,prices=prices)
    matrices = {}
    for k,samples in sorts.items():
        cells = []
        for s in range(3):
            row = []
            for rank in range(4):
                if rank == 3:
                    values = [d[s][2]-d[s][0] for d in samples if d[s][2] is not None and d[s][0] is not None]
                else:
                    values = [d[s][rank] for d in samples if d[s][rank] is not None]
                row.append(dict(mean=fmean(values) if values else None,n=len(values)))
            cells.append(row)
        matrices[k] = cells
    return dict(window=window, daily=daily, premia=summarize_premia(daily), sorts=matrices)
