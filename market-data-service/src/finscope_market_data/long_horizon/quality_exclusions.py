"""Matched opportunity sets for the retrospective cash-flow concentration checks."""
from collections import Counter

import numpy as np

from . import quality_inputs, quality_order, quality_scores, signals, starts
from .quality_scores import ORIGINAL, Section

SCREEN = "CASH_VETO"
# Keep the exact order published in the protocol. Never change this list when another run performs better.
LISTS = {"positive": ("601919", "600873", "600919"), "negative": ("600502", "600177", "000719")}
PAIRS = {"positive": ("POS_CASH", "POS_EP"), "negative": ("NEG_CASH", "NEG_EP"),
         "statements": ("STATEMENTS", ORIGINAL)}
RULES = ("POS_CASH", "POS_EP", "NEG_CASH", "NEG_EP", "STATEMENTS")


def check_lists(attribution):
    row = attribution["rows"][SCREEN]
    for side, codes in LISTS.items():
        if tuple(r["code"] for r in row[side][:3]) != codes:
            raise ValueError("双边剔除的代码与已登记归因不符")


def remove(frame, scores, blocked):
    """Filter before rank buffers and correlation limits. Keep all remaining scores unchanged."""
    keep = ~np.isin(frame.codes, list(blocked))
    if keep.all():
        return frame, scores
    return (signals.Sample(frame.codes[keep], frame.prices[keep], frame.returns[:, keep],
                           frame.amounts[:, keep], frame.average[keep]), scores[keep])


def without_estimates(codes, available, day, data):
    """Only reconsider the uncovered tail. Keep the statement dates and amounts gate unchanged."""
    more = set()
    vetoed = set()
    periods = quality_inputs.periods(day)
    for code in codes:
        if code in available:
            continue
        values, _ = quality_scores.disclosed(data, code, day, periods)
        if values is not None:
            more.add(code)
            if values[2] > 0 and values[3] <= 0:
                vetoed.add(code)
    return more, vetoed


def variants(sample, original, data, expected):
    frame, day = sample.frame, sample.audit["day"]
    added, vetoed = without_estimates(frame.codes, sample.available, day, data)
    if day != expected["day"] or len(added) != expected["reasons"].get("noEstimate", 0):
        raise ValueError("仅放开估算要求不得改变报表口径")
    pools = {ORIGINAL: frame, SCREEN: sample.pools[SCREEN]}
    scores = {ORIGINAL: original, SCREEN: sample.scores[SCREEN]}
    for side, codes in LISTS.items():
        for key, parent in zip(PAIRS[side], (SCREEN, ORIGINAL), strict=True):
            pools[key], scores[key] = remove(pools[parent], scores[parent], codes)
    pools["STATEMENTS"], scores["STATEMENTS"] = remove(pools[SCREEN], scores[SCREEN], vetoed)
    audit = dict(day=day, more=len(added), vetoed=len(vetoed))
    return Section(frame, sample.prices, scores, sample.available, audit, pools)


def frames(tape, data, revised, followup):
    grid = quality_inputs.snapshot_dates(tape.days)
    samples = {}
    for (day, months), prior, sealed in zip(grid.items(), revised["signals"], followup["signals"], strict=True):
        index = tape.days.index(day)
        sample = quality_order.section(tape, index, data, months, prior)
        base, _, scores = starts.monthly_scores(tape, index)
        if sample.audit != sealed or not np.array_equal(base.codes, sample.frame.codes):
            raise ValueError("现金流筛查原始排序或池子变化")
        samples[index] = variants(sample, scores[ORIGINAL], data, prior)
    return samples


def differences(books):
    result = Counter()
    screened = books[SCREEN]["base"]["selections"]
    for key in RULES:
        parent = ORIGINAL if key.endswith("_EP") else SCREEN
        blocked = {code for side, codes in LISTS.items() if key in PAIRS[side] for code in codes}
        for row, ref in zip(books[key]["base"]["selections"], books[parent]["base"]["selections"], strict=True):
            if row["day"] != ref["day"] or blocked.intersection(row["targets"]):
                raise ValueError("剔除后信号日期或目标有误")
            result[key] += len(set(row["targets"]) - set(ref["targets"]))
    if not screened:
        raise ValueError("缺少筛查信号")
    return dict(result)
