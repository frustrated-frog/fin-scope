"""Earnings estimates, leave-one-out breadth and signed turnover. Fixed in 11f33574."""
from collections import Counter

import numpy as np

from ..paper import cross_experiment_archive as sealed
from . import earnings_inputs as inputs, income_protocol, quality_scores, signals

PRIMARY = "DUAL"
BASE = income_protocol.PRIMARY
RULES = (PRIMARY, BASE, "ACCEL", "PEERS", "CHANGE", "LAG", "FRESH", "PURE", "VOLUME", "PLUS")
SPANS = ("middle", "latest")
DEADBAND = .0005
MIN_PEERS = 10


def earnings(codes, snapshots):
    """Three trailing values, divided by the same oldest positive sales amount."""
    rows = np.array([[table.get(code, (None, None, None))[:3] for code in codes]
                     for table in snapshots], dtype=float)
    cap, ps, pe = rows.transpose(2, 0, 1)
    ok = (np.isfinite(rows).all(axis=2) & (cap > 0) & (ps > 0) & (pe != 0)).all(axis=0)
    latest, previous, old = cap[:, ok] / pe[:, ok]
    denominator = cap[2, ok] / ps[2, ok]
    raw = np.array([latest - previous, latest - 2 * previous + old]) / denominator
    if not np.isfinite(raw).all():
        raise ValueError("估算盈利出现非有限值")
    result = np.full((2, len(codes)), np.nan)
    result[:, ok] = np.where(np.abs(raw) <= DEADBAND, 0., raw)
    return result


def breadth(codes, growth, sectors):
    """Neither the issuer nor its validity enters its own peer numerator or denominator."""
    if len(codes) != len(growth) or len(set(codes)) != len(codes):
        raise ValueError("同行证券重复或缺少对应变化量")
    size, valid, votes = Counter(), Counter(), Counter()
    unit = (np.sign(growth) + 1.) / 2.
    buckets = [sectors.get(code) for code in codes]
    for sector, score in zip(buckets, unit, strict=True):
        if sector:
            size[sector] += 1
            if np.isfinite(score):
                valid[sector] += 1
                votes[sector] += score
    result = np.full(len(codes), np.nan)
    for i, sector in enumerate(buckets):
        known = np.isfinite(unit[i])
        n = valid[sector] - int(known)
        if sector and n >= MIN_PEERS and 2 * n >= size[sector] - 1:
            result[i] = (votes[sector] - (unit[i] if known else 0.)) / n
    return result


def persistence(frame):
    amounts, returns = frame.amounts[-20:], frame.returns[-20:]
    if (amounts.shape != (20, len(frame.codes)) or returns.shape != amounts.shape or np.min(amounts) <= 0
            or not np.isfinite(amounts).all() or not np.isfinite(returns).all()):
        raise ValueError("成交持续性需要二十个同日有效量价")
    signed = amounts * np.sign(returns)
    return np.median(signed.reshape(4, 5, -1).sum(axis=1) / amounts.reshape(4, 5, -1).sum(axis=1), axis=0)


def factors(frame, data, day, lag):
    dates, edition = inputs.required(data.dates, day, lag)
    sectors = data.industries[edition.cutoff]
    growth, acceleration = earnings(frame.codes, [data.ratios[d] for d in dates])
    peers = breadth(frame.codes, growth, sectors)
    valid, known = np.isfinite(growth), np.isfinite(peers)
    audit = dict(dates=list(dates), vintage=edition.cutoff, matched=sum(k in sectors for k in frame.codes),
                 valued=int(valid.sum()), peers=int(known.sum()), common=int((valid & known).sum()),
                 flat=int((acceleration == 0.).sum()))
    return tuple(map(signals.percentile, (acceleration, peers, growth))), valid & known, audit


def section(original, data):
    frame = original.frame
    day = original.audit["day"]
    (a, i, g), mask, audit = factors(frame, data, day, 0)
    (late_a, late_i, _), _, late = factors(frame, data, day, 1)
    v = signals.percentile(persistence(frame))
    base = original.scores[BASE]
    stale = inputs.expired(day, audit["vintage"])
    blend = 2 * base + a + i
    scores = dict(DUAL=blend, BALANCED=base, ACCEL=2 * base + a, PEERS=2 * base + i, CHANGE=2 * base + g + i,
                  LAG=2 * base + late_a + late_i, FRESH=2 * base + a if stale else blend, PURE=a + i,
                  VOLUME=2 * base + v, PLUS=blend + v)
    proof = dict(codes=frame.codes.tolist(), common=mask.tolist(), scores={k: s.tolist() for k, s in scores.items()})
    details = dict(day=day, count=len(frame.codes), original=original.audit["scoreDigest"],
                   stale=stale, current=audit, delayed=late, digest=sealed.digest(proof))
    return quality_scores.Section(frame, original.prices, scores, frozenset(frame.codes[mask].tolist()), details)
