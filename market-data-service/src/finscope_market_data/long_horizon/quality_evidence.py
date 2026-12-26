"""Pre-registered contrasts. Reused history and overlapping starts stay descriptive."""
from collections import Counter
from math import prod
from statistics import fmean, median

from . import replay, statistics
from .quality_scores import FUND, ORIGINAL, PRIMARY, RULES

PAIRS = (tuple((key, control) for key in RULES for control in (ORIGINAL, FUND))
         + ((PRIMARY, "NO_CASH"), ("RECENT", "LAGGED")))


def compare(dates, nav, coverage, *, family=PAIRS, endpoints=None):
    points = statistics.month_points(dates[1:]) if endpoints is None else endpoints
    if (any(len(values) != len(dates) for values in nav.values())
            or [r["day"] for r in coverage] != [dates[i] for i in points if i < len(dates) - 1]):
        raise ValueError("财报信号、净值与完整月错位")
    changes = [{k: statistics.change(values, a, b) for k, values in nav.items()}
               for a, b in zip(points, points[1:])]
    pairs = {f"{key}-{ref}": [row[key] - row[ref] for row in changes] for key, ref in family}
    tests = statistics.paired_tests(pairs, family=tuple(pairs))
    by_state = {}
    for state, rising in (("up", True), ("down", False)):
        observations = [row for i, row in enumerate(changes) if (coverage[i]["market60"] >= 0) == rising]
        means = {k: fmean(row[k] for row in observations) if observations else None for k in nav}
        by_state[state] = dict(months=len(observations), means=means)
    return dict(months=len(changes), tests=tests, states=by_state)


def yearly(dates, nav):
    intervals = statistics.intervals(dates[1:])
    splits = []
    for year, (a, b) in intervals.items():
        if year.isdigit():
            nets = {key: statistics.change(series, a, b) for key, series in nav.items()}
            splits.append(dict(year=year, start=dates[a+1], end=dates[b], nets=nets))
    for row in splits:
        row["omitted"] = {key: prod(1 + other["nets"][key] for other in splits if other != row) - 1
                          for key in nav}
    return splits


def coverage_summary(coverage):
    if not coverage or any(row["eligible"] <= 0 or row["matched"] < 0
                           or row["matched"] + sum(row["reasons"].values()) != row["eligible"]
                           or (row["latest"] and row["latest"] >= row["day"]) for row in coverage):
        raise ValueError("财报覆盖或生效时点无效")
    minimum = min(coverage, key=lambda r: r["matched"] / r["eligible"])
    reasons = Counter()
    for row in coverage:
        reasons.update(row["reasons"])
        enough = row["matched"] >= 100 and row["matched"] * 2 >= row["eligible"]
        if enough != row["sufficient"]:
            raise ValueError("财报有效样本门槛与计数不一致")
    return dict(signals=len(coverage), eligible=sum(row["eligible"] for row in coverage),
                matched=sum(row["matched"] for row in coverage), minimum=minimum["matched"] / minimum["eligible"],
                poorest=minimum["day"], insufficient=sum(not r["sufficient"] for r in coverage),
                reasons=dict(reasons))


def selections(samples, paths, *, rules=RULES):
    available = {sample.audit["day"]: sample.available for sample in samples.values()}
    targets = {}
    for key in (*rules, ORIGINAL):
        choices = paths[key]["selections"]
        if [r["day"] for r in choices] != list(available):
            raise ValueError("选股信号与当期财报有效样本错位")
        targets[key] = {r["day"]: set(r["targets"]) for r in choices}
    output = {}
    for key, series in targets.items():
        ref = "NO_CASH" if key == PRIMARY and "NO_CASH" in targets else PRIMARY
        output[key] = dict(total=sum(map(len, series.values())),
                           missing=sum(len(t - available[day]) for day, t in series.items()),
                           changed=sum(len(t - targets[ORIGINAL][day]) for day, t in series.items()),
                           changedPeer=sum(len(t - targets[ref][day]) for day, t in series.items()))
    return output


def rolling(years, controls, *, rules=RULES):
    if not years or len(years) != len(controls):
        raise ValueError("缺少配对现金起点")
    summary = {}
    for key in rules:
        summary[key] = {}
        for case in replay.CASES:
            rows = [row["accounts"][key][case] for row in years]
            nets = [r["net"] for r in rows]
            wins, goals = Counter(), 0
            for net, control in zip(nets, controls, strict=True):
                wins[ORIGINAL] += int(net > control["accounts"][ORIGINAL][case]["net"])
                for name, value in control["references"].items():
                    wins[name] += int(net > value)
                goals += int(net - control["references"]["000300"] >= .50)
            summary[key][case] = dict(count=len(nets), wins=dict(wins), aboveGoal=goals, median=median(nets),
                                      losses=sum(v < 0 for v in nets), minimum=min(nets), maximum=max(nets),
                                      pending=sum(r["pending"] > 0 for r in rows),
                                      worstDrawdown=min(r["drawdown"] for r in rows))
    return summary


def decisions(rows, controls, years, summary, coverage):
    def leads(index, case):
        net = rows[index]["accounts"][PRIMARY][case]["net"]
        against = controls[index]
        return net > max(against["accounts"][ORIGINAL][case]["net"], against["references"][FUND])

    roll = summary[PRIMARY]["base"]
    return dict(
        coverage=not coverage["insufficient"],
        accounting=not any(row["accounts"][key][case]["pending"] for case in replay.CASES
                           for key, book in ((PRIMARY, rows), (ORIGINAL, controls)) for row in book),
        full=leads(0, "base"), restart=leads(1, "base"),
        friction=leads(0, "friction"), delay=leads(0, "delay"),
        starts=all(roll["wins"][k] * 2 > roll["count"] for k in (ORIGINAL, FUND)),
        drawdown=(rows[0]["accounts"][PRIMARY]["base"]["drawdown"]
                  >= controls[0]["accounts"][ORIGINAL]["base"]["drawdown"]),
        omitted=bool(years) and all(y["omitted"][PRIMARY] > max(y["omitted"][ORIGINAL], y["omitted"][FUND])
                                    for y in years),
    )


def summarize(rows, controls, years, coverage):
    if len(rows) != len(controls) or [r["kind"] for r in controls[:2]] != ["full", "holdout"]:
        raise ValueError("对照账户数量或起点不符")
    for row, control in zip(rows, controls, strict=True):
        if any(row[k] != control[k] for k in ("signal", "start", "end", "days", "kind")):
            raise ValueError("对照账户日期错位")
    summary = rolling(rows[2:], controls[2:])
    counts = coverage_summary(coverage)
    gates = decisions(rows, controls, years, summary, counts)
    return dict(rolling=summary, coverage=counts, gates=gates, eligible=all(gates.values()))
