"""Verify all referenced inputs and books, then expose the compact historical comparison."""
from datetime import datetime
import gzip
import json
from math import isclose, isfinite

from ..paper import cross_experiment_archive as sealed
from . import archive, protocol, quality_evidence, quality_inputs, replay, results, starts, statistics
from .quality_scores import FUND, ORIGINAL, PRIMARY, RULES

VERSION = "quality-growth-v1"
PROTOCOL = "6a7b2966"


def folder(root, *, revised=False):
    base = results.location(root, protocol.END) / VERSION
    return base / "cash-review-v1" if revised else base


def identity(baseline, revision=None):
    key = dict(version=VERSION, protocol=PROTOCOL, baseline=baseline["digest"], primary=PRIMARY, target=FUND)
    if revision:
        key["reviewOf"] = revision
    return key


def checked(path, limit):
    if not path.is_file() or path.is_symlink() or path.stat().st_size > limit * 1024**2:
        raise ValueError("质量成长档案缺失或大小异常")
    return path.read_bytes()


def proof_bytes(directory, digest):
    if len(digest) != 64 or set(digest) - set("0123456789abcdef"):
        raise ValueError("无效的质量成长账本标识")
    raw = checked(directory / (digest + ".json.gz"), 32)
    if archive.fingerprint(raw) != digest:
        raise ValueError("质量成长账本摘要不匹配")
    return raw


def baseline_path(root, first):
    raw = proof_bytes(starts.folder(root, protocol.END), first["proof"])
    book = json.loads(gzip.decompress(raw))[ORIGINAL]["base"]
    if (len(book["curve"]) != first["days"] or book["curve"][0]["day"] != first["start"]
            or book["curve"][-1]["day"] != first["end"]):
        raise ValueError("原盈价比账本日期不一致")
    return book


def save_book(root, books, *, check_only, revised=False):
    return save_in(folder(root, revised=revised), books, check_only=check_only)


def save_in(directory, books, *, check_only):
    raw = gzip.compress(archive.canonical(books), compresslevel=4, mtime=0)
    digest = archive.fingerprint(raw)
    if check_only:
        proof_bytes(directory, digest)
    else:
        archive.publish(directory / (digest + ".json.gz"), raw)
    return digest


def source_stats(sources):
    result = {}
    for kind in ("income", "cash", "ratios"):
        batch = [item for item in sources if item["kind"] == kind]
        result[kind] = dict(parts=len(batch), rows=sum(item["count"] for item in batch),
                            first=batch[0]["day"], last=batch[-1]["day"])
    return result


def check_sources(root, sources, days):
    if [(s["kind"], s["day"]) for s in sources] != quality_inputs.needed(days):
        raise ValueError("质量成长输入日期不完整")
    for item in sources:
        path = quality_inputs.location(root, item["kind"], item["day"])
        if archive.file_proof(path, 4) != item["fileDigest"]:
            raise ValueError("归档财报或历史估值发生变化")


def check_rows(root, rows, checks, *, revised=False):
    check_books(folder(root, revised=revised), rows, checks, RULES)


def check_books(directory, rows, checks, rules):
    expected = set(rules)
    cases = set(replay.CASES)
    width = len(expected) * len(cases)
    days = fills = 0
    for row in rows:
        days += row["days"]
        proof_bytes(directory, row["proof"])
        if set(row["accounts"]) != expected:
            raise ValueError("质量成长规则不完整")
        for group in row["accounts"].values():
            if set(group) != cases:
                raise ValueError("质量成长情景不完整")
            for item in group.values():
                if (not -1 <= item["drawdown"] <= 0 or not isfinite(item["net"]) or item["net"] <= -1
                        or min(item["pending"], item["fills"], item["costRate"], item["basisGaps"]) < 0):
                    raise ValueError("质量成长账户指标无效")
                fills += item["fills"]
    if checks["accounts"] != len(rows) * width or checks["accountDays"] != days * width or checks["fills"] != fills:
        raise ValueError("质量成交与日账核对数量不符")


def check_curves(result, dates, baseline):
    curves = result["curves"]
    if set(curves) != set((*RULES, ORIGINAL)):
        raise ValueError("质量成长净值对照不完整")
    for key, path in curves.items():
        row = baseline["launches"][0] if key == ORIGINAL else result["launches"][0]
        base = row["accounts"][key]["base"]
        if (len(path) != len(dates) or not all(isfinite(v) and v > 0 for v in path)
                or path[0] != protocol.CAPITAL or not isclose(statistics.change(path, 0, -1), base["net"], abs_tol=1e-10)
                or not isclose(statistics.drawdown(path), base["drawdown"], abs_tol=1e-10)):
            raise ValueError("净值与已封存账户不匹配")


def validate(root, baseline, dates, result, *, revised=False):
    sources = result["sources"]
    days = protocol.dates()
    if (days[days.index(protocol.FIRST_SIGNAL):] != list(dates)
            or [r["day"] for r in result["signals"]] != protocol.signals(days)):
        raise ValueError("财报信号与原报告日期不符")
    check_sources(root, sources, days)
    rows = result["launches"]
    check_rows(root, rows, result["checks"], revised=revised)
    check_curves(result, dates, baseline)
    summary = quality_evidence.summarize(rows, baseline["launches"], result["years"], result["signals"])
    tests = result["comparison"]["tests"]
    months = len(statistics.month_points(dates[1:])) - 1
    if (summary != result["summary"] or set(tests) != {f"{k}-{ref}" for k, ref in quality_evidence.PAIRS}
            or result["comparison"]["months"] != months or any(t["months"] != months for t in tests.values())):
        raise ValueError("质量成长统计与配对账户不符")


def read(root, baseline, dates, *, revision=None):
    path = folder(root, revised=bool(revision)) / "report.json"
    if not path.exists() and not path.is_symlink():
        return None
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 2 * 1024**2:
        raise ValueError("质量成长报告无效")
    item = sealed.read(path, identity(baseline, revision))
    result = dict(item["result"])
    validate(root, baseline, dates, result, revised=bool(revision))
    sources = result.pop("sources")
    return dict(result, inputs=source_stats(sources), inputDigest=sealed.digest(sources),
                digest=item["digest"], createdAt=item["createdAt"], **item["identity"])


def finish(root, baseline, dates, report, *, check_only, revision=None):
    path = folder(root, revised=bool(revision)) / "report.json"
    key = identity(baseline, revision)
    if check_only:
        saved = sealed.read(path, key)
        if not saved or saved["result"] != report:
            raise ValueError("质量成长重放与原档不一致")
    else:
        validate(root, baseline, dates, report, revised=bool(revision))
        sealed.publish(path, key, datetime.now(archive.ZONE), report)
    return read(root, baseline, dates, revision=revision)
