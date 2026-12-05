"""Cross-sectional evidence for historical scores and observable return labels."""
from math import isfinite
from statistics import fmean

from scipy.stats import spearmanr


def compare(groups):
    frames = []
    for at, rows in sorted(groups.items()):
        measured = [(code, score, ret) for code, score, ret in rows if isfinite(score) and isfinite(ret)]
        if len(measured) < 5 or len({x[1] for x in measured}) == 1 or len({x[2] for x in measured}) == 1:
            continue
        ordered = sorted(measured, key=lambda x: (x[1], x[0]))
        top, bottom = ordered[-max(1, len(ordered)//4):], ordered[:max(1, len(ordered)//4)]
        ic = spearmanr([x[1] for x in measured], [x[2] for x in measured]).statistic
        frames.append(dict(at=at, count=len(measured), ic=float(ic),
                           spread=fmean(x[2] for x in top)-fmean(x[2] for x in bottom),
                           topPositive=fmean(x[2] > 0 for x in top)))
    return dict(frames=len(frames), days=len({row["at"][:10] for row in frames}),
                rows=sum(row["count"] for row in frames),
                rankIC=fmean(row["ic"] for row in frames) if frames else None,
                positiveFrames=sum(row["ic"] > 0 for row in frames),
                topSpread=fmean(row["spread"] for row in frames) if frames else None,
                topPositive=fmean(row["topPositive"] for row in frames) if frames else None)
