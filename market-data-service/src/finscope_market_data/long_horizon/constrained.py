"""Candidate and industry restrictions for later studies, isolated from the registered v2 ranker."""
from collections import defaultdict

import numpy as np

from . import signals


def ranks(frame, score, held, *, buffered=True, eligible=None, group_limit=None):
    if eligible is None and group_limit is None:
        return signals.ranks(frame, score, held, buffered=buffered)
    order = np.lexsort((frame.codes, -score)).tolist()
    if eligible is not None:
        order = [i for i in order if frame.codes[i] in eligible]
    if group_limit is not None:
        groups, limit = group_limit
        if len(groups) != len(frame.codes) or type(limit) is not int or limit < 1:
            raise ValueError("分组数量或席位上限不符")
        counts = defaultdict(int)
    keep = [i for i in order[:signals.BUFFER] if frame.codes[i] in held] if buffered else []
    chosen, unit = [], []
    for j in keep + order:
        if j in chosen:
            continue
        if group_limit is not None and counts[groups[j]] >= limit:
            continue
        vector = frame.returns[:, j] - frame.returns[:, j].mean()
        vector /= max(float(np.linalg.norm(vector)), 1e-12)
        if sum(float(previous @ vector) > .65 for previous in unit) >= 2:
            continue
        unit.append(vector)
        chosen.append(j)
        if group_limit is not None:
            counts[groups[j]] += 1
        if len(chosen) == signals.SLOTS:
            break
    return [str(frame.codes[i]) for i in chosen]
