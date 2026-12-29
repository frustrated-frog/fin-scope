"""Serve only pinned offline summaries. No trading inputs or replay code in the request path."""
from functools import lru_cache
import json

from ..paper import cross_experiment_archive as sealed
from . import archive, protocol, results, style_funds

BASELINE = "3783d2034f3ce20b112fbc8c30abe8858fef839d7109a53357174add2e2060aa"
STYLES = "986b02475aca995dd5461b60a72fcf24c3c4f19f3ea543fe9a628be1684f0264"
BUDGET = "overnight-budget-v1"
CARRY = "8ae268b31692b7f079bfbd44ce428cad8483d46509772f8814f83aad872395b6"
REINVESTED = "d68946ed95db1d4e23166382233b1d5bbbae22598366836fb7cd2fc37e9900b4"
REVIEW = "e8d4b82d3ae31c584c5d32e0cfa7a89bd6fb06d3788f1d6e4902b510641dfe64"
STUDIES = {
    BUDGET: ("隔夜强度与波动预算", "3aa5e8b4588df28b3749729c1de3191518f9f463f71888a3b60e198607209c08"),
    "steady-path-v1": ("跑赢频率与隔夜风险", "972fcad0f30cec90c2b759db88550115ecabd7de382c9966cef6b3c1a76adab4"),
    "durable-value-v1": ("持续盈利与估值", "e560766d980c2fdf0dd4c0fa818cbed1456fe57d3b36170d2c3d1df20f05e587"),
}
LIMIT = 1024**2


def snapshot(path):
    """Missing, unreadable and readable are distinct. Bound both I/O and the response cache."""
    try:
        if path.parent.is_symlink() or path.is_symlink():
            return b""
        if not path.exists():
            return None
        if not path.is_file() or path.stat().st_size > LIMIT:
            return b""
        with path.open("rb") as stream:
            raw = stream.read(LIMIT + 1)
        return raw if len(raw) <= LIMIT else b""
    except OSError:
        return b""


def checked(raw, expected):
    item = json.loads(raw)
    if not isinstance(item, dict) or item.pop("digest", None) != expected or sealed.digest(item) != expected:
        raise ValueError("研究摘要与已核验版本不一致")
    return item


def decode(raw, expected):
    item = checked(raw, expected)
    return dict(**item["result"], **item["identity"], digest=expected)


def attach_review(result, raw):
    item = checked(raw, REVIEW)
    policies = [p for p in ("continuous", "reinvested") if p in result]
    if item["identity"]["haircut"] != .2 or any(
            item["identity"][p] != result[p]["study"] or p not in item["result"] for p in policies):
        raise ValueError("逐年归因与对应账户的估值口径不符")
    for policy in policies:
        result[policy]["review"] = dict(digest=REVIEW, rules=item["result"][policy])


@lru_cache(maxsize=1)
def render(inputs, carry, reinvested, review):
    """The cache key contains the exact bytes read on this request, including corrupt replacements."""
    studies, errors = [], []
    for version, label, digest, raw in inputs:
        if raw is None:
            continue
        try:
            result = decode(raw, digest)
            for part in result["parts"].values():
                del part["months"]
            studies.append(result)
        except (KeyError, TypeError, ValueError, ArithmeticError, RecursionError):
            errors.append(f"{label}的摘要未通过校验，已停用该实验展示。")
            continue
        if version == BUDGET and carry is not None:
            try:
                result["continuous"] = decode(carry, CARRY)
                if reinvested is not None:
                    result["reinvested"] = decode(reinvested, REINVESTED)
            except (KeyError, TypeError, ValueError, ArithmeticError, RecursionError):
                name = "股息再投资" if "continuous" in result else "一次入金"
                errors.append(f"{name}的摘要未通过校验，已保留其他结果。")
            if "continuous" in result and review is not None:
                try:
                    attach_review(result, review)
                except (KeyError, TypeError, ValueError, ArithmeticError, RecursionError):
                    errors.append("逐年归因和缺价压力未通过校验，已保留原账户。")
    data = dict(status="NOT_RUN", through=str(protocol.END))
    if studies or errors:
        data.update(status="READY", baseline=BASELINE, styles=STYLES, factorStudies=dict(studies=studies, errors=errors))
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def payload(root, *, direct=False):
    folder = root / archive.FOLDER
    inputs = tuple((version, label, digest, snapshot(folder / version / "summary.json"))
                   for version, (label, digest) in STUDIES.items())
    if direct and any(raw is not None for *_, raw in inputs):
        verify_parents(root)
    carry = snapshot(folder / "overnight-carry-v1" / "summary.json") if any(
        version == BUDGET and raw for version, _, _, raw in inputs) else None
    reinvested = snapshot(folder / "overnight-payments-v1" / "summary.json") if carry else None
    review = snapshot(folder / "carry-review-v1" / "summary.json") if carry else None
    return render(inputs, carry, reinvested, review)


def verify_parents(root):
    """A direct visit checks the original ledger and both ETF anchors, without unrelated studies."""
    try:
        original = results.read(root)
        if original and original["digest"] == BASELINE:
            styles = style_funds.read(root, protocol.END, original)
            if styles and styles["digest"] == STYLES:
                return
    except (OSError, ValueError, KeyError, IndexError, TypeError, ArithmeticError, RecursionError) as exc:
        raise ValueError("原始账本或基金参照未通过核验") from exc
    raise ValueError("缺少配套的原始账本或基金参照")


def attach(root, record, inline):
    try:
        paths = (root / archive.FOLDER / version / "summary.json" for version in STUDIES)
        if not any(p.parent.is_symlink() or p.is_symlink() or p.exists() for p in paths):
            return
        if record.get("digest") != BASELINE or record.get("styleFunds", {}).get("digest") != STYLES:
            raise ValueError("原始账本或基金参照与已验证版本不一致")
        if inline:
            record["factorStudies"] = json.loads(payload(root))["factorStudies"]
        else:
            record["factorDeferred"] = True
    except (KeyError, OSError, ValueError, TypeError):
        record["factorError"] = "因子实验与当前研究或基金参照不匹配，已保留其他研究。"
