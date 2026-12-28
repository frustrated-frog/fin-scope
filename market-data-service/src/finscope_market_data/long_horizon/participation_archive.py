"""Local, write-once replay books pinned to the reviewed dividend study. No paper state."""
from datetime import datetime
import gzip
from io import BytesIO
import json
from math import isfinite
import re

from ..paper import cross_experiment_archive as sealed
from . import archive, income_archive, income_protocol as spec, participation as rules, quality_archive, replay

VERSION = "participation-v1"
PARENT = "d68009da5d15718bd201a00b38faa54cfb73b0ee18680e2dba40c3a65b42b8c6"
COUNT = 4080


def folder(root):
    return income_archive.folder(root, revised=True) / VERSION


def parent(root):
    prior = income_archive.read(root)
    current = income_archive.read(root, prior) if prior else None
    if not current or current["digest"] != PARENT or prior["inputs"] != current["inputs"]:
        raise ValueError("缺少协议指定的同源分红强度修订档")
    return current


def identity(current):
    policy = {k: [rules.settings(k, state) for state in (True, False)] for k in rules.RULES}
    return dict(version=VERSION, plan="32734bdc", study=current["digest"], primary=rules.PRIMARY,
                config=sealed.digest(dict(policy=policy, lookback=rules.LENGTH, cases=replay.CASES, spans=spec.SPANS)))


def unpack(directory, proof):
    raw = quality_archive.proof_bytes(directory, proof)
    limit = 96 * 1024**2
    with gzip.GzipFile(fileobj=BytesIO(raw)) as stream:
        content = stream.read(limit + 1)
    if len(content) > limit:
        raise ValueError("行情参与账本解压大小异常")
    return json.loads(content)


def check_part(root, source, part):
    rows, trials, counts = source["launches"], part["trials"], part["checks"]
    total = len(rules.RULES) * len(replay.CASES)
    if (len(rows) != len(trials) or counts["accounts"] != len(rows) * total
            or counts["accountDays"] != sum(r["days"] for r in rows) * total
            or counts["controls"] != len(rows) * len(replay.CASES)
            or counts["priceChecks"] != counts["fills"] or part["sourceDigest"] != source["sourceDigest"]):
        raise ValueError("行情参与起点或逐笔核对数量不符")
    for new, old in zip(part["signals"], source["signals"], strict=True):
        if ({k: v for k, v in new.items() if k != "participationDigest"} != old
                or not re.fullmatch("[0-9a-f]{64}", new["participationDigest"])):
            raise ValueError("月末行情参与信号与原档不符")
    fills = 0
    for row, trial in zip(rows, trials, strict=True):
        metrics = trial["accounts"]
        if (row["proof"] != trial["source"] or set(metrics) != set(rules.RULES)
                or metrics[rules.ORIGINAL] != row["accounts"][rules.ORIGINAL]):
            raise ValueError("行情参与对照与原始账本不同")
        for group in metrics.values():
            if set(group) != replay.CASES.keys():
                raise ValueError("行情参与交易情景缺失")
            for item in group.values():
                if (not all(isfinite(x) for x in item.values()) or not -1 <= item["drawdown"] <= 0
                        or not 0 <= item["exposure"] <= 1 or item["net"] <= -1 or item["costRate"] < 0
                        or any(type(item[k]) is not int or item[k] < 0 for k in ("fills", "pending", "basisGaps"))):
                    raise ValueError("行情参与指标无效")
                fills += item["fills"]
        quality_archive.proof_bytes(folder(root), trial["proof"])
    if counts["fills"] != fills:
        raise ValueError("行情参与成交笔数不符")


def validate(root, current, result):
    if (current["digest"] != PARENT or set(result) != set(spec.SPANS)
            or sum(part["checks"]["accounts"] for part in result.values()) != COUNT):
        raise ValueError("行情参与实验缺少预定区间或账户")
    for name, part in result.items():
        check_part(root, current["parts"][name], part)


def read_file(path, key, mb=4):
    if not path.exists() and not path.is_symlink():
        return None
    if path.is_symlink() or not path.is_file() or path.stat().st_size > mb * 1024**2:
        raise ValueError("行情参与研究附件类型或大小错误")
    return sealed.read(path, key)


def read(root, current):
    item = read_file(folder(root) / "report.json", identity(current))
    if item:
        validate(root, current, item["result"])
    return item


def finish(path, key, data, check_only):
    if check_only:
        item = read_file(path, key)
        if not item or item["result"] != data:
            raise ValueError("行情参与研究重算与封存档不一致")
        return item
    return sealed.publish(path, key, datetime.now(archive.ZONE), data)
