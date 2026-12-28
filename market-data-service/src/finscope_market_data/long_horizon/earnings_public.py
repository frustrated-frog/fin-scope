"""Build the read-only workbench appendix from verified replays. No bootstrapping in HTTP requests."""
import argparse
from collections import Counter
from pathlib import Path

from ..paper import cross_experiment_archive as sealed
from . import earnings_archive as archive, earnings_audit as audit, earnings_evidence as ev
from . import earnings_inputs as inputs, earnings_issues as issues, earnings_review as review
from . import earnings_signals as model, income_archive, income_public, participation_archive as store
from . import protocol, replay, results, statistics, style_funds

VERSION = "earnings-summary-v1"


def load(root, funds=None):
    current = store.parent(root)
    if funds is not None:
        income_public.source(root, income_archive.read(root), current, funds)
    manifest = inputs.load(root, current)[1]
    report = archive.read(root, current, manifest)
    if not report:
        raise ValueError("缺少盈利研究的账本")
    folder = archive.folder(root)
    ledger = store.read_file(folder / "review.json", review.identity(report))
    seats = store.read_file(folder / "seats.json", audit.identity(report))
    if (not ledger or not seats or set(ledger["result"]) != set(model.SPANS)
            or set(seats["result"]) != set(model.SPANS)):
        raise ValueError("缺少盈利研究的估值或逐股复核")
    key = dict(version=VERSION, plan=report["identity"]["plan"], study=report["digest"], parent=current["digest"],
               ledger=ledger["digest"], seats=seats["digest"], family=ev.FAMILY, primary=model.PRIMARY)
    return key, current["parts"], report["result"], ledger["result"], seats["result"]


def risks(source, data, audit_data):
    output = {}
    known = {code: day for code, day in issues.RIGHTS}
    for key in model.RULES:
        pending = basis = 0
        stale, actions = [], Counter()
        for i, (row, trial, findings) in enumerate(zip(source["launches"], data["trials"],
                                                       audit_data["findings"], strict=True)):
            records = {(r["rule"], r["case"]): r for r in findings}
            if len(records) != len(findings) or any(k not in model.RULES or c not in replay.CASES for k, c in records):
                raise ValueError("权益回查重复或多出未知规则")
            for case, metric in trial["accounts"][key].items():
                entry = records.get((key, case), {})
                rights, marks = entry.get("rights", {}), entry.get("marks", [])
                end = row["end"]
                count = len(rights) + sum(m["day"] == end for m in marks)
                if (count != metric["pending"] or not rights.keys() <= known.keys()
                        or any(type(n) is not int or n <= 0 for n in rights.values())):
                    raise ValueError("原始待核数量与配股、期末估值不一致")
                actions.update(rights.keys())
                pending += int(bool(metric["pending"]))
                basis += metric["basisGaps"]
                for mark in marks:
                    if (not mark["last"] < mark["day"] <= end or mark["shares"] <= 0 or mark["mark"] <= 0
                            or (mark["nextDay"] and mark["nextDay"] <= mark["day"])):
                        raise ValueError("估值缺口日期或持仓有误")
                    stale.append(dict(trial=i, case=case, **mark))
        output[key] = dict(pending=pending, basisGaps=basis, rights=dict(actions), marks=stale,
                           endStale=sum(m["trial"] > 0 for m in stale))
    return output


def part(name, source, data, ledger, seats, tests=None):
    review.check(name, source, data, ledger["carry"])
    months = ev.periods(name, source, data, ledger, seats)
    windows, paths = ev.windows(source, data, ledger["carry"], months)
    annual = {mode: ev.annual(windows, paths["base"][mode]) for mode in ev.MODES}
    first = source["launches"][0]
    references = {k: dict(net=first["references"][k], drawdown=statistics.drawdown(source["nav"][k]))
                  for k in ev.REFS}
    full = data["trials"][0]["accounts"]
    for pair, item in zip(review.PAIRS, ledger["relative"], strict=True):
        left, right = pair
        spread = full[left]["base"]["net"] - full[right]["base"]["net"]
        if ((item["left"], item["right"]) != pair
                or round(spread * replay.CASES["base"][0] * 100) != item["cents"]):
            raise ValueError("盈利研究逐股归因与全期差额不一致")
    return dict(signal=first["signal"], start=first["start"], end=first["end"], days=first["days"],
                checks=data["checks"], prefixes=data["prefixes"], references=references,
                full=full, annual=annual, windows=windows, paths=paths, months=months,
                tests=ev.paired(months) if tests is None else {k: dict(t) for k, t in tests.items()},
                risk=risks(source, data, ledger), relative=ledger["relative"])


def derive(key, source, data, ledger, seats, tests=None):
    parts = {name: part(name, source[name], data[name], ledger[name], seats[name],
                        None if tests is None else tests[name]) for name in model.SPANS}
    ev.adjust(parts)
    for item in parts.values():
        item["gates"] = ev.gates(item)
    advance = all(all(p["gates"].values()) for p in parts.values())
    return dict(**key, advance=advance, parts=parts)


def proof(result):
    return dict(tests={k: p["tests"] for k, p in result["parts"].items()}, digest=sealed.digest(result))


def available(root):
    path = archive.folder(root) / "summary.json"
    if path.is_symlink() or path.parent.is_symlink() or path.exists() and not path.is_file():
        raise ValueError("盈利研究附件类型不符")
    return path.is_file()


def primary(root, material):
    path = archive.folder(root) / "summary.json"
    saved = store.read_file(path, material[0], 1)
    if not saved:
        raise ValueError("盈利研究汇总缺失")
    result = derive(*material, tests=saved["result"]["tests"])
    if proof(result) != saved["result"]:
        raise ValueError("盈利研究判断或复核内容与归档不一致")
    return dict(result, createdAt=saved["createdAt"], digest=saved["digest"])


def read(root, funds=None):
    if not available(root):
        return None
    material = load(root, funds)
    item = primary(root, material)
    # The optional descendant depends on this primary proof; it cannot alter the original decision.
    from . import earnings_limits_public
    try:
        limits = earnings_limits_public.read(root, material, item)
        if limits:
            item["limitsStudy"] = limits
    except (KeyError, OSError, ValueError, TypeError, IndexError, ArithmeticError):
        item["limitsError"] = "行业与盈利限制对照未通过档案核验，已单独暂停显示。"
    return item


def report(root):
    """Separate RPC payload so the research index stays small even with many paper jobs."""
    try:
        if not available(root):
            return dict(status="NOT_RUN", through=str(protocol.END))
        original = results.read(root)
        funds = style_funds.read(root, protocol.END, original) if original else None
        if not funds:
            raise ValueError("缺少原行情或基金参照")
        item = read(root, funds)
        if not item:
            raise ValueError("盈利扩散研究缺失")
        return dict(status="READY", through=str(protocol.END), baseline=original["digest"], styles=funds["digest"],
                    earningsBreadth=item)
    except (KeyError, OSError, ValueError, TypeError, IndexError, ArithmeticError) as error:
        raise ValueError("盈利扩散的原研究、行业名单、账本或比较结果未通过核验") from error


def run(root, *, check_only=False):
    material = load(root)
    result = derive(*material)
    item = store.finish(archive.folder(root) / "summary.json", material[0], proof(result), check_only)
    print(item["digest"], "具备新增数据检验条件", result["advance"])
    for name, data in result["parts"].items():
        print(name, data["annual"], data["gates"], data["tests"][model.BASE])
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="对盈利扩散两段回放执行二十二项联合校正和准入判定")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.root, check_only=args.verify)
