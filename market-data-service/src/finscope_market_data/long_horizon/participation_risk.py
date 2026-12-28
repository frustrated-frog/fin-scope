"""Post-hoc paired drawdown checks on the six already sealed account paths."""
import argparse
from math import isfinite
from pathlib import Path

from . import income_protocol as spec, participation as rules, participation_archive as store, replay, statistics

VERSION = "participation-risk-v1"


def identity(study):
    return dict(version=VERSION, replay=study["digest"])


def point(book, start, end):
    """Use the prior close, then reset the high water mark within every window."""
    curve = book["curve"]
    if not 0 <= start < end <= len(curve):
        raise ValueError("年度起止越界")
    before = curve[start - 1] if start else None
    opening = before["equity"] if before else book["capital"]
    rows = curve[start:end]
    path = [opening, *(r["equity"] for r in rows)]
    if not all(isfinite(x) and x > 0 for x in path):
        raise ValueError("年度净值无效")
    pending = sum(r.get(k, 0) for r in rows for k in ("unresolved", "writeDowns", "longGaps"))
    pending += rows[-1].get("stale", 0)
    return dict(net=statistics.change(path, 0, -1), drawdown=statistics.drawdown(path),
                flagged=int(pending > 0 or bool(before and before.get("stale"))))


def account(book, dates, metric, case):
    rows = book["curve"]
    if ([r["day"] for r in rows] != dates[1:] or book["capital"] != replay.CASES[case][0]
            or point(book, 0, len(rows)) != expected(metric)):
        raise ValueError("年度核对未还原原始账本日期、成本情景或净值")


def expected(metric):
    return dict(net=metric["net"], drawdown=metric["drawdown"], flagged=int(metric["pending"] > 0))


def part(directory, name, source, study):
    dates, trials = source["dates"], study["trials"]
    windows = spec.windows(name, dates)[1:]
    full = store.unpack(directory, trials[0]["proof"])
    output = {}
    for case in replay.CASES:
        output[case] = {}
        for key in rules.RULES:
            book = full[key][case]
            account(book, dates, trials[0]["accounts"][key][case], case)
            rows = [point(book, a, b) for _, a, b in windows]
            output[case][key] = {field: [r[field] for r in rows] for field in ("net", "drawdown", "flagged")}
    del full
    # Every cash restart is already summarized in the parent. Audit each against its own daily ledger.
    for (_, a, b), trial in zip(windows, trials[1:], strict=True):
        chunk = store.unpack(directory, trial["proof"])
        for key in rules.RULES:
            for case in replay.CASES:
                account(chunk[key][case], dates[a:b+1], trial["accounts"][key][case], case)
        del chunk
    return output


def validate(name, source, study, data, *, rule_keys=rules.RULES, original=rules.ORIGINAL):
    dates, trials = source["dates"], study["trials"]
    windows = spec.windows(name, dates)[1:]
    if set(data) != set(replay.CASES) or len(windows) != len(trials) - 1:
        raise ValueError("缺少年度情景或独立起点")
    nav = source["nav"][original]
    for case, group in data.items():
        if set(group) != set(rule_keys):
            raise ValueError("年度规则集合有变化")
        for key, series in group.items():
            if (set(series) != {"net", "drawdown", "flagged"}
                    or any(len(v) != len(windows) for v in series.values())):
                raise ValueError("年度窗口字段或数量不符")
            full = trials[0]["accounts"][key][case]
            for i, (_, a, b) in enumerate(windows):
                net, dd, flag = (series[k][i] for k in ("net", "drawdown", "flagged"))
                if (type(net) not in (int, float) or not isfinite(net) or net <= -1
                        or type(dd) not in (int, float) or not full["drawdown"] <= dd <= min(net, 0)
                        or type(flag) is not int or flag not in (0, 1)):
                    raise ValueError("年度回撤、收益或待核标记异常")
                if key == original and case == "base":
                    if net != statistics.change(nav, a, b) or dd != statistics.drawdown(nav[a:b+1]):
                        raise ValueError("年度原组和分红强度基准账不符")
                if not a and expected(trials[i+1]["accounts"][key][case]) != dict(net=net, drawdown=dd, flagged=flag):
                    raise ValueError("相同现金起点的首个年度不同")


def run(root, *, check_only=False):
    current = store.parent(root)
    study = store.read(root, current)
    if not study:
        raise ValueError("缺少行情参与原始账本")
    directory = store.folder(root)
    outputs = {}
    for name in spec.SPANS:
        source, data = current["parts"][name], study["result"][name]
        outputs[name] = part(directory, name, source, data)
        validate(name, source, data, outputs[name])
    item = store.finish(directory / "risk.json", identity(study), outputs, check_only)
    print(item["digest"])
    return item


def public(root, current, study, parts):
    item = store.read_file(store.folder(root) / "risk.json", identity(study), 1)
    if not item:
        return None
    if set(item["result"]) != set(spec.SPANS):
        raise ValueError("年度风险核对缺少历史区间")
    output = {}
    for name, data in item["result"].items():
        evidence = study["result"][name]
        validate(name, current["parts"][name], evidence, data)
        trials, windows = evidence["trials"][1:], parts[name]["windows"]
        output[name] = {}
        for case, group in data.items():
            cash = {}
            for key in rules.RULES:
                rows = [expected(t["accounts"][key][case]) for t in trials]
                cash[key] = {field: [r[field] for r in rows] for field in ("net", "drawdown", "flagged")}
            paths = dict(carry=group, cash=cash)
            if case == "base":
                for mode, paths_by_rule in paths.items():
                    for key, series in paths_by_rule.items():
                        if series["net"] != [w[mode]["nets"][key] for w in windows]:
                            raise ValueError("年度收益与原标准情景不一致")
            output[name][case] = paths
    return dict(**identity(study), digest=item["digest"], parts=output)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="核对全部五种情景的连续持有与空仓重启年度收益、回撤和待核标记")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.root, check_only=args.verify)
