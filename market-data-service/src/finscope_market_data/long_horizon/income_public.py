"""Validate the three research receipts against one another before presenting aggregate comparisons."""
from collections import Counter
from math import isclose

from ..paper import cross_experiment_archive as sealed
from . import cash_notices, early_archive, early_repair, income_archive, income_audit
from . import income_liquidity, income_notices, income_protocol as spec, income_timing_report
from . import participation_public, protocol, quality_review, replay, results


def source(root, prior, current, funds):
    # Reuse the sealed source index rather than rereading the entire TDX quote history on a page view.
    original = results.read(root, with_evidence=True)
    if not original or not funds or funds.get("originalDigest") != original["digest"]:
        raise ValueError("派现强度和原行情或基金参照档案不匹配")
    mid = early_repair.metadata(root)["result"]["proof"]
    if early_archive.fingerprint(early_repair.material(root) / (mid + ".bin.gz"), 160) != mid:
        raise ValueError("派现强度的中段行情文件有变化")
    sources = dict(original["evidence"]["sources"], aliases=early_repair.ALIASES,
                   cashNotices=[vars(v) for v in (*cash_notices.NOTICES, *quality_review.NOTICES)])
    if sealed.digest(sources) != prior["parts"]["latest"]["sourceDigest"]:
        raise ValueError("派现强度使用的原行情或权益公告不同")
    sources.update(incomeCash=[vars(v) for v in income_notices.CASH
                               if protocol.FIRST_SIGNAL < v.ex <= str(protocol.END)], incomeHalts=[])
    part = current["parts"]["latest"]
    market = original["study"]
    if (sealed.digest(sources) != part["sourceDigest"] or market["dates"] != part["dates"]
            or market["index"] != part["nav"]["000300"] or market["passive"] != part["nav"]["510300"]
            or any(funds["curves"][k] != part["nav"][k] for k in ("510880", "512890"))):
        raise ValueError("分红强度复验与同一时期行情、指数或风格参照不同")


def validate_audit(name, prior, part, check):
    if (check["review"] != income_audit.differences(prior, part) or set(check["changes"]) != set(spec.RULES)
            or set(check["effects"]) != set(spec.RULES[1:])):
        raise ValueError("首版、复核版及分配核对汇总不一致")
    for item, day in zip(check["prefixes"], income_audit.CUTOFFS[name], strict=True):
        if (item["through"] != day or day not in part["dates"] or not item["digest"] or item["codes"] < 100
                or item["paths"] != len(replay.CASES) * len(spec.RULES)
                or item["signals"] != sum(s["day"] < day for s in part["signals"])):
            raise ValueError("删除未来行情后的持仓复核不完整")
    accounts = part["launches"][0]["accounts"]
    for key, effect in check["effects"].items():
        full = effect["full"]
        net = accounts[spec.PRIMARY]["base"]["net"] - accounts[key]["base"]["net"]
        components = sum(full[k] for k in ("added", "omitted", "shared"))
        if not isclose(components, net, abs_tol=1e-9) or not isclose(full["net"], net, abs_tol=1e-9):
            raise ValueError("逐股收益归因与两组实际收益差不符")


def validate_liquidity(name, part, stress):
    rows = part["launches"]
    if set(stress) != set(spec.RULES):
        raise ValueError("无成交估值诊断缺少对照规则")
    for key, item in stress.items():
        accounts = rows[0]["accounts"][key]["base"]
        full, rolling = item["full"], item["rolling"]
        found = part["summary"]["rolling"][key]["base"]
        if (item["days"] != sum(r["days"] for r in rows) or full["days"] != rows[0]["days"]
                or not 0 <= full["longDays"] <= full["staleDays"] <= full["days"]
                or not 0 <= full["endShare"] <= full["maxShare"] <= 1
                or rolling["count"] != len(rows) - 1 or rolling["book"]["losses"] != found["losses"]
                or not 0 <= rolling["ending"] <= rolling["stale"] <= rolling["count"]
                or any(rolling["book"]["wins"][k] != found["wins"][k] for k in ("510300", spec.SPANS[name][2]))):
            raise ValueError("无成交估值与原账户日、暴露或滚动汇总不一致")
        for case, weight in zip(income_liquidity.SCENARIOS, (0., .2, 1.), strict=True):
            row = full["scenarios"][case]
            expected = (1 + accounts["net"]) * (1 - weight * full["endShare"]) - 1
            if (row["peak"] not in part["dates"] or row["trough"] not in part["dates"]
                    or not -1 <= row["drawdown"] <= 0 or not isclose(row["net"], expected, abs_tol=1e-7)
                    or case == "book" and not isclose(row["drawdown"], accounts["drawdown"], abs_tol=1e-9)):
                raise ValueError("无成交估值与实际回撤或期末金额不一致")


def receipt(path, identity):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 256 * 1024:
        raise ValueError("派现强度复核附件缺失或无效")
    return sealed.read(path, identity)


def available(root):
    location = income_audit.path(root)
    if location.is_symlink():
        raise ValueError("派现强度复核附件不能是链接")
    return location.exists()


def report(root):
    """Load the optional study separately, binding both underlying cutoffs for the browser."""
    from . import style_funds
    missing = dict(status="NOT_RUN", through=str(protocol.END))
    if not available(root):
        return missing
    original = results.read(root)
    if not original:
        raise ValueError("原研究不在当前截止日")
    funds = style_funds.read(root, protocol.END, original)
    if not funds:
        raise ValueError("分红强度缺少相应基金参照")
    try:
        study = public(root, funds)
    except (KeyError, OSError, ValueError, TypeError, IndexError, ArithmeticError) as error:
        raise ValueError("派现强度的行情、账本或估值诊断未通过复核") from error
    if not study:
        return missing
    return dict(status="READY", through=str(protocol.END), baseline=original["digest"], styles=funds["digest"],
                incomeStrength=study)


def attach_timing(root, current):
    try:
        appendix = income_timing_report.read(root, current)
        if appendix:
            current["openingStress"] = appendix
    except (KeyError, OSError, ValueError, TypeError, IndexError, ArithmeticError, EOFError):
        current["timingError"] = "开盘压力的原始账本、时点或归因未通过核对，仅保留原研究。"


def attach_participation(root, current):
    try:
        appendix = participation_public.read(root, current)
        if appendix:
            current["participation"] = appendix
    except (KeyError, OSError, ValueError, TypeError, IndexError, ArithmeticError, EOFError):
        current["participationError"] = "行情参与的账本、收益归因或权益核对不一致，保留原分红强度研究。"


def public(root, funds):
    if not available(root):
        return None
    location = income_audit.path(root)
    prior = income_archive.read(root)
    current = income_archive.read(root, prior) if prior else None
    if not current:
        raise ValueError("缺少分红强度原账或复核账")
    source(root, prior, current, funds)
    audit = receipt(location, income_audit.identity(current))
    stress = receipt(income_liquidity.path(root), income_liquidity.identity(current))
    current["auditDigest"] = audit["digest"]
    current["liquidityDigest"] = stress["digest"]
    attach_timing(root, current)
    attach_participation(root, current)
    current["cases"] = {k: dict(capital=c, friction=f, delay=d) for k, (c, f, d) in replay.CASES.items()}
    for name, part in current["parts"].items():
        evidence = audit["result"][name]
        marks = stress["result"][name]
        validate_audit(name, prior["parts"][name], part, evidence)
        validate_liquidity(name, part, marks)
        counts = Counter()
        for row in part["launches"]:
            counts.update(row.pop("issues")["counts"])
            row.pop("proof")
        part.pop("signals")
        part.update(events=dict(counts), liquidity=marks, audit=evidence)
    return current
