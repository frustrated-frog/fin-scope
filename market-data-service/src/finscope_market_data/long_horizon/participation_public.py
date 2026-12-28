"""Validate archived comparisons without loading live data, fitting a model or exposing orders."""
from math import fsum, isclose, isfinite, prod
from statistics import fmean

from . import income_protocol as spec, participation as rules, participation_archive as store
from . import participation_attribution, participation_audit, participation_evidence as evidence
from . import participation_review, participation_risk, participation_summary as summary, quality_archive, replay
from . import statistics


def near(x, y):
    return isfinite(x) and isclose(x, y, rel_tol=0., abs_tol=1e-9)


def validate_effects(nets, effects, key, fund):
    if (set(effects) != set(participation_attribution.EFFECTS) or not all(isfinite(v) for v in effects.values())
            or max(effects["fees"], effects["slippage"]) > 0
            or not near(effects["tracking"], nets["510300"] - nets["000300"])
            or not near(effects["style"], nets[fund] - nets["510300"])
            or not near(fsum(effects.values()), nets[key] - nets["000300"])):
        raise ValueError("相对沪深 300 的七项归因不平")


def sample(row, fund, expected):
    values = row["nets"]
    if (set(values) != {"000300", "510300", fund, *rules.RULES} or set(row["effects"]) != set(summary.FOCUS)
            or any(not isfinite(v) or v <= -1 for v in values.values())
            or any(not near(values[k], v) for k, v in expected.items())):
        raise ValueError("收益序列与原账户、基准或滚动窗口不一致")
    for key, effects in row["effects"].items():
        validate_effects(values, effects, key, fund)


def periods(name, part, source, data):
    dates = source["dates"]
    fund = spec.SPANS[name][2]
    points = spec.endpoints(name, dates)
    months = part["months"]
    refs = ("000300", "510300", fund)
    if len(months) != len(points) - 1:
        raise ValueError("行情参与完整月数不符")
    for i, row in enumerate(months):
        a, b = points[i], points[i+1]
        if (row["start"], row["end"], row["market60"]) != (dates[a+1], dates[b], source["signals"][i]["market60"]):
            raise ValueError("行情参与月初信号或月末端点不符")
        sample(row, fund, {k: statistics.change(source["nav"][k], a, b) for k in (*refs, rules.ORIGINAL)})
    for i, (window, old, trial) in enumerate(zip(part["windows"], source["launches"][1:], data["trials"][1:],
                                                 strict=True)):
        if (window["start"], window["end"]) != (old["start"], old["end"]):
            raise ValueError("年度起止日期未对齐")
        carry = {k: prod(1 + m["nets"][k] for m in months[i:i+12]) - 1 for k in rules.RULES}
        cash = {k: trial["accounts"][k]["base"]["net"] for k in rules.RULES}
        reference = {k: old["references"][k] for k in refs}
        sample(window["carry"], fund, {**reference, **carry})
        sample(window["cash"], fund, {**reference, **cash})


def validate_part(name, source, data, part):
    first = source["launches"][0]
    fund = spec.SPANS[name][2]
    if (part["checks"] != data["checks"] or part["full"] != data["trials"][0]["accounts"]
            or part["references"] != {k: first["references"][k] for k in ("000300", "510300", fund)}):
        raise ValueError("行情参与全期账或参照有变化")
    periods(name, part, source, data)
    months, tests = part["months"], part["tests"]
    for k in evidence.peers(name):
        test = tests[k]
        mean = fmean(m["nets"][rules.PRIMARY] - m["nets"][k] for m in months)
        if not near(mean, test["mean"]) or not test["lower"] <= test["upper"]:
            raise ValueError("行情参与的月度比较未还原")
    for k in rules.RULES:
        count = sum(v["pending"] > 0 for trial in data["trials"] for v in trial["accounts"][k].values())
        if part["risk"][k]["pending"] != count:
            raise ValueError("行情参与账本风险数量错误")
        for mode in summary.MODES:
            if part["annual"][k][mode] != evidence.annual(name, part["windows"], k, mode):
                raise ValueError("行情参与年度计数错误")
    for k in summary.FOCUS:
        linked = part["effects"][k]
        if ((linked["start"], linked["end"]) != (first["start"], first["end"])
                or not near(linked["net"], part["full"][k]["base"]["net"])
                or not near(linked["index"], part["references"]["000300"])):
            raise ValueError("行情参与全期收益不符")
        validate_effects({k: linked["net"], **part["references"]}, linked["effects"], k, fund)
    if part["regimes"] != evidence.regimes(months, fund) or part["gates"] != evidence.gates(name, part):
        raise ValueError("行情参与分类或研究结论不符")


def cash_review(root, study):
    directory = store.folder(root)
    receipt = store.read_file(directory / "notices.json", participation_review.identity(study), 1)
    if not receipt:
        raise ValueError("缺少行情参与首版的权益核对")
    data = receipt["result"]
    if data["rights"] != {"600089": 80, "600118": 40, "601108": 20} or len(data["cash"]) != 5:
        raise ValueError("权益核对缺少配股或停牌事件")
    cases = []
    for row, old in zip(data["cash"], study["result"]["latest"]["trials"][:5], strict=True):
        if row["source"] != old["proof"] or row["cases"].keys() != replay.CASES.keys() or row["accounts"] != 30:
            raise ValueError("停牌应收复核与首版账本不符")
        quality_archive.proof_bytes(directory / "cash", row["proof"])
        for case, item in row["cases"].items():
            if (item["before"] != old["accounts"]["BETA"][case] or item["quantity"] <= 0
                    or not near(item["credited"], item["quantity"] * .04)
                    or item["after"]["pending"] != item["before"]["pending"] - 2):
                raise ValueError("停牌应收复核与登记日股数或待核数不符")
            cases.append(item)
    return dict(digest=receipt["digest"], rights=data["rights"], affected=len(cases),
                ordersChanged=sum(v["tradesChanged"] for v in cases), full=data["cash"][0]["cases"]["base"])


def read(root, current):
    path = store.folder(root) / "summary.json"
    if not path.exists() and not path.is_symlink():
        return None
    study = store.read(root, current)
    audit = participation_audit.read(root, study) if study else None
    if not audit:
        raise ValueError("行情参与研究缺少回放和截点核验")
    item = store.read_file(path, summary.identity(study, audit), 1)
    parts = item["result"]
    for (name, key), value in evidence.adjust(parts).items():
        if parts[name]["tests"][key]["adjusted"] != value:
            raise ValueError("行情参与比较没有合并校正")
    for name, part in parts.items():
        validate_part(name, current["parts"][name], study["result"][name], part)
        part["linked"] = evidence.linked(part["months"])
    report = dict(version=store.VERSION, digest=item["digest"], study=current["digest"], replay=study["digest"],
                  audit=audit["digest"], notices=cash_review(root, study), parts=parts)
    try:
        risk = participation_risk.public(root, current, study, parts)
        if risk:
            report["annualRisk"] = risk
    except (KeyError, OSError, ValueError, TypeError, IndexError, ArithmeticError, AttributeError):
        report["annualRiskError"] = "年度风险核对未通过，其余行情参与研究保留"
    return report
