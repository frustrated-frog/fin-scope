"""Immutable long-history study. Reports expose aggregate evidence, never executable signals."""
from datetime import datetime
from math import isclose, isfinite

from ..paper import cross_experiment_archive as sealed
from . import archive, early_archive, early_repair, income_evidence as evidence, income_prices
from . import income_protocol as spec, income_sources, protocol, quality_archive, quality_evidence, replay, statistics


def folder(root, *, revised=False):
    base = spec.folder(root) / "study"
    return base / "notice-review" if revised else base


def identity(root, prior=None):
    key = dict(version=spec.VERSION, protocol="0f0f9fa8", past=income_prices.metadata(root)["digest"],
               middle=early_repair.metadata(root)["digest"], primary=spec.PRIMARY,
               plan=sealed.digest(dict(rules=spec.RULES, spans=spec.SPANS, cases=replay.CASES)))
    if prior:
        key["reviewOf"] = prior["digest"]
        key["reviewProtocol"] = "5afbf7e2"
    return key


def proof(root):
    past = income_prices.metadata(root)["result"]
    if early_archive.fingerprint(income_prices.folder(root) / (past["proof"] + ".bin.gz"), 160) != past["proof"]:
        raise ValueError("分红核验的历史行情文件不同")
    sources = [early_archive.fingerprint(income_sources.path(root, k, v), 8) for k, v in income_sources.required()]
    return sealed.digest(dict(archive=sources, monthly=early_archive.sources(root)))


def validate_part(root, name, part, *, revised):
    rows, dates, nav, signals = (part[k] for k in ("launches", "dates", "nav", "signals"))
    windows = spec.windows(name, dates)
    funds = {"000300", "510300", "510880"} | ({"512890"} if name != "past" else set())
    required = [d for d, after in zip(dates, dates[1:]) if d[:7] != after[:7]]
    if (dates != sorted(set(dates)) or [s["day"] for s in signals] != required
            or set(nav) != funds | set(spec.RULES) or not part["sourceDigest"]
            or any(not 0 <= s["payers"] <= s["complete"] <= s["eligible"] or
                   not 0 <= s["missing"] <= s["complete"] or not s["scoreDigest"] for s in signals)):
        raise ValueError("派息有效样本、信号时间或净值范围不符")
    if any(len(path) != len(dates) or not all(isfinite(v) and v > 0 for v in path) for path in nav.values()):
        raise ValueError("分红组合缺少部分净值")
    if part["checks"]["priceChecks"] != part["checks"]["fills"]:
        raise ValueError("分红组合价限核对数量错误")
    quality_archive.check_books(folder(root, revised=revised), rows, part["checks"], spec.RULES)
    for row, (kind, a, b) in zip(rows, windows, strict=True):
        if ((row["kind"], row["signal"], row["start"], row["end"], row["days"]) !=
                (kind, dates[a], dates[a+1], dates[b], b-a) or
                row["references"] != {k: statistics.change(nav[k], a, b) for k in funds}):
            raise ValueError("分红现金起点或参考收益错位")
    for rule in spec.RULES:
        actual = rows[0]["accounts"][rule]["base"]
        if (nav[rule][0] != protocol.CAPITAL
                or not isclose(statistics.change(nav[rule], 0, -1), actual["net"], abs_tol=1e-10)
                or not isclose(statistics.drawdown(nav[rule]), actual["drawdown"], abs_tol=1e-10)):
            raise ValueError("派息组合净值与账户结果不符")
    years = quality_evidence.yearly(dates, nav)
    if part["years"] != years or part["summary"] != evidence.summary(name, rows, signals, nav, years):
        raise ValueError("派息账户年度、滚动起点或观察条件不一致")


def validate(root, result, *, revised):
    parts = result["parts"]
    if (result["inputs"] != proof(root) or
            sum(p["checks"]["accounts"] for p in parts.values()) != spec.COUNT):
        raise ValueError("分红策略的历史资料或账户总数不符")
    for name, part in parts.items():
        validate_part(root, name, part, revised=revised)
    for (name, key), p in evidence.adjusted(parts).items():
        if parts[name]["comparison"]["tests"][key]["adjusted"] != p:
            raise ValueError("十八项检验未共同校正")


def read(root, prior=None):
    path = folder(root, revised=bool(prior)) / "report.json"
    if not path.exists() and not path.is_symlink():
        return None
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 4 * 1024**2:
        raise ValueError("分红强度研究档案无效")
    item = sealed.read(path, identity(root, prior))
    validate(root, item["result"], revised=bool(prior))
    return dict(item["result"], digest=item["digest"], createdAt=item["createdAt"], **item["identity"])


def finish(root, result, *, check_only=False, prior=None):
    path = folder(root, revised=bool(prior)) / "report.json"
    key = identity(root, prior)
    if check_only:
        saved = sealed.read(path, key)
        if not saved or saved["result"] != result:
            raise ValueError("分红强度重算与历史原档有差异")
    else:
        validate(root, result, revised=bool(prior))
        sealed.publish(path, key, datetime.now(archive.ZONE), result)
    return read(root, prior)
