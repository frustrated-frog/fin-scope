"""Sealed early-period evidence with no dependency on a forward portfolio or on network access."""
from datetime import datetime
from hashlib import file_digest

from ..paper import cross_experiment_archive as sealed
from . import archive, early_evidence as evidence, early_protocol as spec, early_repair, early_sources
from . import quality_archive, quality_evidence


def folder(root):
    return spec.folder(root) / "study-v1"


def identity(prices):
    return dict(version=spec.VERSION, protocol="7eca0f1f", priceProtocol="e397fa4e",
                prices=prices["digest"], tests=sealed.digest(spec.TESTS))


def fingerprint(path, limit):
    if not path.is_file() or path.is_symlink() or path.stat().st_size > limit * 1024**2:
        raise ValueError("跨期资料缺失或过大")
    with path.open("rb") as data:
        return file_digest(data, "sha256").hexdigest()


def sources(root):
    return [dict(kind=k, day=d, proof=fingerprint(early_sources.path(root, k, d), 8))
            for k, d in early_sources.required()]


def validate(root, report, prices):
    proof = prices["result"]["proof"]
    if (report["sources"] != sources(root) or
            fingerprint(early_repair.material(root) / (proof + ".bin.gz"), 160) != proof):
        raise ValueError("跨期输入与重放时的资料不同")
    signals = report["signals"]
    if [s["day"] for s in signals] != spec.months() or set(report["parts"]) != set(spec.RULES):
        raise ValueError("早期信号日期或区间不一致")
    coverage = [r["reports"] for r in signals if r["day"] >= spec.QUALITY]
    if ([r["day"] for r in coverage] != list(spec.snapshots())
            or report["coverage"] != quality_evidence.coverage_summary(coverage)):
        raise ValueError("跨期财报覆盖不一致")
    parts = report["parts"]
    for name, part in parts.items():
        checks = part["checks"]
        quality_archive.check_books(folder(root), part["launches"], checks, spec.RULES[name])
        if checks["priceChecks"] != checks["fills"]:
            raise ValueError("跨期价限核验数量不平")
        evidence.confirm(name, part)
    for (name, key), p in evidence.adjusted(parts).items():
        if parts[name]["comparison"]["tests"][key]["adjusted"] != p:
            raise ValueError("九项检验未统一校正")


def read(root):
    path = folder(root) / "report.json"
    if not path.exists() and not path.is_symlink():
        return None
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 3 * 1024**2:
        raise ValueError("早期复验摘要无效")
    prices = early_repair.metadata(root)
    item = sealed.read(path, identity(prices))
    result = dict(item["result"])
    validate(root, result, prices)
    result.pop("sources")
    raw = prices["result"]
    repair = {k: raw[k] for k in ("metrics", "overlap", "limits", "omissions")}
    repair["patch"] = {k: v for k, v in raw["patch"].items() if k != "members"}
    return dict(result, repair=repair, digest=item["digest"], createdAt=item["createdAt"], **item["identity"])


def finish(root, report, prices, *, check_only):
    path = folder(root) / "report.json"
    key = identity(prices)
    if check_only:
        saved = sealed.read(path, key)
        if not saved or saved["result"] != report:
            raise ValueError("跨期现金账户重算不一致")
    else:
        validate(root, report, prices)
        sealed.publish(path, key, datetime.now(archive.ZONE), report)
    return read(root)
