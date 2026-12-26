"""Post-hoc comparison with two fixed investable style references. No change to the primary test."""
import argparse
from datetime import date, datetime
from pathlib import Path

import numpy as np

from ..paper import cross_experiment_archive as sealed
from ..providers.tdx_package import TdxDailyPackageService
from . import archive, results, statistics
from .protocol import END

VERSION = "style-funds-v1"
FUNDS = {"510880": "上证红利", "512890": "中证红利低波动"}
CONTROL = "510300"


def series(root, report):
    """Anchor the ETF ratios at the same close, with every package bound to the primary ledger."""
    study = report["study"]
    sources = report["evidence"]["sources"]["packages"]
    nav = {code: [1.] for code in (CONTROL, *FUNDS)}
    for i, day in enumerate(study["dates"]):
        content = archive.read_package(root / archive.FOLDER / "batches" / (day.replace("-", "") + ".zip"))
        if archive.fingerprint(content) != sources[day]:
            raise ValueError(f"{day} 日包不属于该次回放")
        bars = TdxDailyPackageService.parse_style_references(content, date.fromisoformat(day))
        by_code = {r.symbol.code: r for r in bars if r.symbol.market.value == "SH"}
        if set(by_code) != set(nav) or len(bars) != len(nav):
            raise ValueError(f"{day} 风格对照缺失或重复")
        for code, path in nav.items():
            bar = by_code[code]
            if (bar.volume <= 0 or bar.close <= 0 or bar.previous_close <= 0
                    or abs(bar.close / bar.previous_close - 1) > .15):
                raise ValueError(f"{day} {code} 对照价格异常")
            if i:
                path.append(path[-1] * bar.close / bar.previous_close)
    passive = np.asarray(study["passive"], dtype=float)
    if not np.allclose(nav.pop(CONTROL), passive / passive[0], rtol=1e-9, atol=1e-10):
        raise ValueError("510300 与原报告不一致，暂停风格比较")
    return nav


def compare(strategy, fund, start, end, months):
    x = np.asarray(strategy[start:end + 1])
    y = np.asarray(fund[start:end + 1])
    a, b = np.diff(x) / x[:-1], np.diff(y) / y[:-1]
    valid = len(a) > 1 and np.std(a) > 1e-12 and np.std(b) > 1e-12
    spread = [statistics.change(strategy, l, r) - statistics.change(fund, l, r)
              for l, r in zip(months, months[1:])]
    return dict(correlation=float(np.corrcoef(a, b)[0, 1]) if valid else None,
                months=len(spread), wins=sum(s > 0 for s in spread),
                average=float(np.mean(spread)) if spread else None,
                gap=statistics.change(strategy, start, end) - statistics.change(fund, start, end))


def evaluate(study, nav):
    rows = {}
    for key, window in study["periods"].items():
        start, end = window["offset"], window["until"]
        points = statistics.month_points(study["dates"][start + 1:end + 1])
        months = [i + start for i in points]
        funds = {}
        for code, path in nav.items():
            funds[code] = dict(net=statistics.change(path, start, end),
                               drawdown=statistics.drawdown(path[start:end + 1]),
                               completeNet=statistics.change(path, start, months[-1]) if len(months) > 1 else None,
                               comparisons={s["key"]: compare(s["equity"], path, start, end, months)
                                            for s in study["strategies"]})
        rows[key] = dict(funds=funds, completeThrough=study["dates"][months[-1]] if len(months) > 1 else None)
    return dict(funds=FUNDS, curves=nav, periods=rows)


def identity(original):
    return dict(version=VERSION, originalDigest=original["digest"])


def location(root, through, *, prior=False):
    return results.location(root, through, prior=prior) / (VERSION + ".json")


def read(root, through, original, *, prior=False):
    path = location(root, through, prior=prior)
    if not path.exists() and not path.is_symlink():
        return None
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024**2:
        raise ValueError("风格对照文件无效")
    record = sealed.read(path, identity(original))
    value = record["result"]
    length = len(original["study"]["dates"])
    if (value["funds"] != FUNDS or set(value["curves"]) != set(FUNDS)
            or set(value["periods"]) != set(original["study"]["periods"])
            or any(len(path) != length or not all(v > 0 and np.isfinite(v) for v in path)
                   for path in value["curves"].values())):
        raise ValueError("风格基准或日期不一致")
    return dict(value, **record["identity"], digest=record["digest"])


def run(root):
    report = results.read(root, END, with_evidence=True)
    if not report:
        raise ValueError("需要先封存原始回放")
    value = evaluate(report["study"], series(root, report))
    sealed.publish(location(root, END), identity(report), datetime.now(archive.ZONE), value)
    return read(root, END, report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="只读提取原日包里的风格参照并独立封存结果")
    parser.add_argument("--root", type=Path, default=Path("data"))
    result = run(parser.parse_args().root)
    print(result["digest"])
    for label, period in result["periods"].items():
        print(label, {code: round(f["net"] * 100, 2) for code, f in period["funds"].items()})
