"""Repeatable research batch. Never enrolls a strategy or writes a paper account."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import correlation
from .alpha_catalysts import FrozenNews
from .alpha_daily import get, save
from .alpha_mechanisms import build, POLICIES
from .alpha_replay import historical
from .alpha_tape import RawTape
from .alpha_trials import Panel, START, SPLIT, END, CAPITALS


def daily_corr(a, b):
    def changes(row):
        p = 1
        ret = []
        for v in row["curve"]:
            n = 1 + v["net"]
            ret.append(n / p - 1)
            p = n
        return ret

    x, y = changes(a), changes(b)
    return correlation(x, y) if len(x) == len(y) and len(set(x)) > 1 and len(set(y)) > 1 else None


def exit_condition(key, days, p, strong, lead, bad, laggards):
    weak = None
    if key == "lead":
        weak = lambda d, c, pos: days.index(d) - pos["start"] >= 3 and pos["sector"] not in lead[d]
    elif key.startswith("lead"):
        weak = lambda d, c, pos: pos["sector"] not in strong[d] or c in laggards[d]
    elif key == "event":
        weak = lambda d, c, pos: (
            c in bad[d]
            or pos["sector"]
            not in {
                s
                for mean, s, _, _ in p.groups[d]
                if mean
                > p.index[p.days[p.days.index(d) - 1]]["close"]
                / p.index[p.days[p.days.index(d) - 6]]["close"]
                - 1
            }
        )
    elif key.startswith("rev"):
        weak = lambda d, c, pos: c in bad[d]
    return weak


def run(root, news_path):
    pair = get(root / "a03-research-pair.json")
    if news_path and news_path.is_file():
        save(root / "alpha-news-source.json", dict(path=str(news_path.resolve())))
    p = Panel(root, END)
    if min(p.groups) != START or max(p.groups) != END:
        raise ValueError("冻结区间的历史行情不完整")
    prev = p.days[p.days.index(START) - 1]
    news = FrozenNews(root, news_path, p.days[p.days.index(START) - 6], END)
    ranks, strong, lead, coverage, examples, bad, laggards = build(p, root, news, pair["spec"])
    news.seal()
    tape = RawTape(root, prev, END)
    report = dict(
        start=START,
        split=SPLIT,
        end=END,
        methods=POLICIES,
        coverage=coverage,
        examples=examples,
        newsVersions=news.archive["versions"],
        results={},
        legacy={},
    )
    for phase, rows in get(root / "alpha-baseline.json")["results"].items():
        ai = get(root / "alpha-daily" / "2026-12-02.json")["results"].get(phase, [])
        report["legacy"][phase] = [
            dict(key="a03" if x["key"] == "ai" else x["key"], capital=x["capital"], net=x["net"])
            for x in rows + ai
            if x["key"] in ("ai", "lead")
        ]

    def job(arg):
        phase, key, cap, days = arg
        weak = exit_condition(key, days, p, strong, lead, bad, laggards)
        row = historical(p, tape, days, ranks[key], key, cap, POLICIES[key][1], 0.06, weak)
        row["candidates"] = sum(len(ranks[key][d]) for d in days)
        print(phase, key, cap, tape.directory.name, len(tape.memo), flush=True)
        return phase, row

    work = [
        (phase, key, cap, days)
        for phase, days in (
            ("检验", [d for d in p.groups if d >= SPLIT]),
            ("开发", [d for d in p.groups if d < SPLIT]),
        )
        for key in POLICIES
        for cap in CAPITALS
    ]
    with ThreadPoolExecutor(4) as ex:
        for phase, row in ex.map(job, work):
            report["results"].setdefault(phase, []).append(row)
    for rows in report["results"].values():
        for r in rows:
            base = next(v for v in rows if v["key"] == "a03" and v["capital"] == r["capital"])
            r["corrA03"] = daily_corr(r, base)
    report["sourceErrors"] = tape.errors
    report["symbols"] = len(tape.memo)
    save(root / "alpha-mechanisms.json", report)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--news-db", type=Path, required=True)
    args = parser.parse_args()
    run(args.data, args.news_db)
