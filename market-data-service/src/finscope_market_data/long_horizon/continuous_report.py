"""Risk, realized holding horizons and drawdown recovery on a single cash deposit per account."""
import argparse
from datetime import date
from math import isclose, isfinite
from pathlib import Path
from statistics import median

from . import analysis, continuous_market as audit, continuous_study as study, factor_evidence
from . import participation_archive as store, participation_risk, replay, risk_budget as model, statistics

SOURCE = "f91f9c68757617ef453ebf960b4349a0afa369f52012bf9d4b6f908b770db63a"
KEY = dict(version=study.VERSION, study=SOURCE, plan=study.KEY["plan"], family=3)
CONTROLS = (model.BASE, "510300", "510880")
HORIZONS = (12, 36, 60)


def profile(dates, nav):
    if len(dates) != len(nav) or not all(v > 0 and isfinite(v) for v in nav):
        raise ValueError("持有期净值缺失或日期错位")
    days = (date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days
    if days <= 0:
        raise ValueError("持有期必须晚于起点")
    top = peak = trough = 0
    drawdown = 0.
    for i, value in enumerate(nav):
        if value >= nav[top]:
            top = i
        loss = value / nav[top] - 1
        if loss < drawdown:
            peak, trough, drawdown = top, i, loss
    recovery = next((dates[i] for i in range(trough, len(nav)) if nav[i] >= nav[peak]), None)
    multiple = nav[-1] / nav[0]
    return dict(net=multiple-1, annualized=multiple**(365.2425/days)-1, drawdown=drawdown, high=dates[peak],
                low=dates[trough], recovery=recovery)


def holding(dates, nav, index, endpoints, months):
    windows = list(zip(endpoints, endpoints[months:]))
    if not windows:
        raise ValueError("完整持有月份不足")
    returns = [statistics.change(nav, a, b) for a, b in windows]
    excess = [r-statistics.change(index, a, b) for r, (a, b) in zip(returns, windows, strict=True)]
    worst = min(returns)
    start, end = windows[returns.index(worst)]
    return dict(months=months, count=len(windows), positive=sum(r > 0 for r in returns),
                beats=sum(x > 0 for x in excess), median=median(returns), worst=worst,
                start=dates[start+1], end=dates[end], goals=sum(x >= .50 for x in excess) if months == 12 else None)


def account(book, dates, metric, case, reset):
    participation_risk.account(book, dates, metric, case)
    rows, capital = book["curve"], book["capital"]
    nav = [capital, *(r["equity"] for r in rows)]
    detail = profile(dates, nav)
    if not all(isclose(detail[k], metric[k], abs_tol=1e-12) for k in ("net", "drawdown")):
        raise ValueError("长期收益或最大回撤与逐日记录不符")
    last = rows[-1]
    totals = analysis.totals(rows)
    if last["cash"] < 0 or not 0 <= last["receivable"] < nav[-1]:
        raise ValueError("账户现金或股息应收异常")
    stats = dict(metric, **detail, capital=capital, equity=nav[-1], cash=last["cash"],
                 receivable=last["receivable"], withoutReceivable=(nav[-1]-last["receivable"])/capital-1,
                 reset=reset, longGaps=totals["longGaps"], staleDays=sum(bool(r.get("stale")) for r in rows),
                 unresolved=totals["unresolved"], writeDowns=totals["writeDowns"])
    return stats, nav


def summarize(directory, raw):
    dates, refs = raw["dates"], raw["refs"]
    points = statistics.month_points(dates[1:])
    if (len(points) != 167 or points[-1] == len(dates)-1 or any(a >= b for a, b in zip(dates, dates[1:]))
            or set(refs) != set(audit.REFERENCES) or raw["checks"]["accounts"] != study.COUNT
            or raw["checks"]["priceChecks"] != raw["checks"]["fills"]):
        raise ValueError("连续核验期间、参照或交易核对计数无效")
    metrics, pnl, nav = {}, {}, refs.copy()
    for rule in model.RULES:
        books = store.unpack(directory, raw["proofs"][rule])
        metrics[rule] = {}
        for case in replay.CASES:
            row, values = account(books[case], dates, raw["metrics"][rule][case], case, raw["reset"][rule][case])
            metrics[rule][case] = row
            if case == "base":
                nav[rule] = values
                pnl[rule] = factor_evidence.attribution(books[case])
        del books
    targets = {k: profile(dates, v) for k, v in refs.items()}
    windows = {k: [holding(dates, v, refs["000300"], points, m) for m in HORIZONS] for k, v in nav.items()}
    months = factor_evidence.periods(dates, nav, points)
    samples = {k: [m["nets"][model.ORIGINAL] - m["nets"][k] for m in months] for k in CONTROLS}
    tests = statistics.paired_tests(samples, family=CONTROLS)
    annual = [0, *(i for i in points[1:] if dates[i][5:7] == "12"), len(dates)-1]
    years = factor_evidence.periods(dates, nav, annual)
    years[0]["complete"] = years[-1]["complete"] = False
    selected = [*points, len(dates)-1]
    series = {k: [v[i]/v[0] for i in selected] for k, v in nav.items()}
    return dict(primary=model.MAIN, tested=model.ORIGINAL, start=dates[1], end=dates[-1], days=len(dates)-1,
                dates=[dates[i] for i in selected], nav=series, metrics=metrics, funds=targets, windows=windows,
                attribution=pnl, checks=raw["checks"], overlap=raw["overlap"], years=years, tests=tests)


def run(root, *, check_only=False):
    directory = study.folder(root)
    saved = store.read_file(directory / "report.json", study.KEY)
    if not saved or saved["digest"] != SOURCE:
        raise ValueError("缺少指定版本的连续持有账本")
    value = summarize(directory, saved["result"])
    item = store.finish(directory / "summary.json", KEY, value, check_only)
    print(item["digest"], value["days"], value["checks"])
    for rule, group in value["metrics"].items():
        print(rule, group["base"])
    return item


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="复核一次入金的 1、3、5 年持有风险与收盘回撤")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.root, check_only=args.verify)
