"""Frozen, local reconstruction files. Only the current two eras in protocol 11f33574."""
from math import isfinite
import re

from ..paper import cross_experiment_archive as sealed
from . import earnings_inputs as inputs, earnings_signals as model, income_archive, income_audit
from . import income_protocol as spec, participation_archive as store, quality_archive, replay

VERSION = "earnings-breadth-v1"
COUNT = 3600
PATHS = len(model.RULES) * len(replay.CASES)


def folder(root):
    return income_archive.folder(root, revised=True) / VERSION


def identity(current, manifest):
    config = dict(rules=model.RULES, cases=replay.CASES, spans={k: spec.SPANS[k] for k in model.SPANS},
                  deadband=model.DEADBAND, minPeers=model.MIN_PEERS, cutoffs=income_audit.CUTOFFS)
    return dict(version=VERSION, plan="11f33574", study=current["digest"], primary=model.PRIMARY,
                config=sealed.digest(config), inputs=sealed.digest(manifest))


def check_signal(new, old, stamps):
    day, size = old["day"], old["complete"]
    if (new["day"] != day or size != new["count"] or old["scoreDigest"] != new["original"]
            or not re.fullmatch("[0-9a-f]{64}", new["digest"])):
        raise ValueError("盈利信号与原股票池不符")
    for lag, label in enumerate(("current", "delayed")):
        dates, edition = inputs.required(stamps, day, lag)
        row = new[label]
        if (row["dates"] != list(dates) or row["vintage"] != edition.cutoff
                or (lag == 0 and new["stale"] is not inputs.expired(day, edition.cutoff))):
            raise ValueError("盈利信号估值日期、行业版本或过期状态不符")
        a, b, common = row["valued"], row["peers"], row["common"]
        if (any(type(row[k]) is not int for k in ("matched", "valued", "peers", "common", "flat"))
                or not 0 <= row["flat"] <= a <= size or not 0 <= b <= row["matched"] <= size
                or not max(0, a + b - size) <= common <= min(a, b)):
            raise ValueError("个股和同行的有效数量不符")


def check_part(directory, name, source, part, stamps):
    rows, trials, counts = source["launches"], part["trials"], part["checks"]
    if (len(rows) != len(trials) or counts["accounts"] != len(rows) * PATHS
            or counts["controls"] != len(rows) * len(replay.CASES)
            or counts["priceChecks"] != counts["fills"] or part["sourceDigest"] != source["sourceDigest"]):
        raise ValueError("盈利研究起点、来源或逐笔核对数量不符")
    for new, old in zip(part["signals"], source["signals"], strict=True):
        check_signal(new, old, stamps)
    for cut, day in zip(part["prefixes"], income_audit.CUTOFFS[name], strict=True):
        if (cut["through"] != day or cut["paths"] != PATHS
                or cut["signals"] != sum(s["day"] < day for s in part["signals"])
                or not re.fullmatch("[0-9a-f]{64}", cut["digest"])):
            raise ValueError("盈利研究截断核对不完整")
    for row, trial in zip(rows, trials, strict=True):
        metrics = trial["accounts"]
        if (row["proof"] != trial["source"] or row["days"] != trial["days"]
                or metrics[model.BASE] != row["accounts"][model.BASE]):
            raise ValueError("盈利研究同起点对照与原档不同")
        for group in metrics.values():
            for item in group.values():
                if (not all(isfinite(x) for x in item.values()) or not 0 <= item["exposure"] <= 1
                        or any(type(item[k]) is not int for k in ("fills", "pending", "basisGaps"))):
                    raise ValueError("盈利研究指标无效")
    quality_archive.check_books(directory, trials, counts, model.RULES)


def validate(root, current, result):
    if (current["digest"] != store.PARENT or set(result) != set(model.SPANS)
            or sum(part["checks"]["accounts"] for part in result.values()) != COUNT):
        raise ValueError("盈利研究缺少预定区间或账户")
    stamps = inputs.dates(current)
    for name, part in result.items():
        check_part(folder(root), name, current["parts"][name], part, stamps)


def read(root, current, manifest):
    item = store.read_file(folder(root) / "report.json", identity(current, manifest))
    if item:
        validate(root, current, item["result"])
    return item
