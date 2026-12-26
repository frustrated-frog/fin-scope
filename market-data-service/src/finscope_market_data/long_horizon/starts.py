"""Counterfactual cash launches, not independent samples or live accounts."""
import argparse
from datetime import datetime
import gzip
import logging
from math import isclose
from pathlib import Path
from statistics import median

from ..paper import cross_experiment_archive as sealed
from . import analysis, archive, cash_notices, market, protocol, replay, results, signals, statistics, style_funds, verify

VERSION = "cash-starts-v1"
RULES = ("DOWNSIDE", "L1", "L4", "EP_ONLY")
LOG = logging.getLogger(__name__)


def launches(dates):
    """Offsets are close-to-close. A launch cannot inherit yesterday's holdings, lots, or costs."""
    ends = statistics.month_points(dates[1:])
    hold = statistics.intervals(dates[1:])["holdout"][0]
    return [("full", 0, len(dates) - 1), ("holdout", hold, len(dates) - 1),
            *(("year", a, b) for a, b in zip(ends, ends[12:]))]


def monthly_scores(tape, i):
    frame = signals.sample(tape, i)
    if len(frame.codes) < 100:
        raise ValueError(f"{tape.days[i]} 可交易截面不足 100 只")
    prices = dict(zip(frame.codes.tolist(), frame.prices.tolist()))
    values = tape.valuations[tape.days[i]]
    ranks = signals.scores(frame, values)
    earnings, _ = signals.value_components(frame.codes, values)
    ranks["EP_ONLY"] = (ranks["L1"] + earnings) / 2
    return frame, prices, ranks


def frames(tape, *, first=protocol.FIRST_SIGNAL):
    indices = (tape.days.index(day) for day in protocol.signals(tape.days) if day >= first)
    return {i: monthly_scores(tape, i) for i in indices}


def launch(tape, samples, columns, start, end):
    if start not in samples or not 0 < start < end < len(tape.days):
        raise ValueError("新账户首日需要已完成的上月末信号")
    groups = {key: [replay.Portfolio(key, case) for case in replay.CASES] for key in RULES}
    paths = [path for group in groups.values() for path in group]
    for i in range(start, end + 1):
        if i > start:
            for path in paths:
                path.account.step(tape, columns, i, path.orders.pop(i, ()))
        if i == end or i not in samples:
            continue
        frame, prices, scores = samples[i]
        for key, group in groups.items():
            targets = signals.ranks(frame, scores[key], group[0].account.positions)
            for path in group:
                path.schedule(i, tape.days[i], targets, prices)
    accounts, evidence = {}, {}
    for key, group in groups.items():
        accounts[key], evidence[key] = {}, {}
        for path in group:
            book = path.account
            nav = analysis.wealth(path)
            row = analysis.performance(path, 0, end - start, nav)
            accounts[key][path.case] = dict(net=row["net"], drawdown=row["drawdown"], pending=row["pending"],
                                             costRate=row["costRate"], fills=row["fills"])
            data = dict(capital=path.capital, orders=book.events, contributions=book.contributions,
                        curve=book.curve, selections=path.selections)
            if path.case == "base":
                verify.account(data, tape, start)
            evidence[key][path.case] = data
    return accounts, evidence


def crosscheck(accounts, reviewed):
    expected = {s["key"]: s["windows"]["full"]["net"] for s in reviewed["study"]["strategies"]}
    challenge = reviewed["study"]["supplement"]["challenge"]["variants"]
    expected["EP_ONLY"] = challenge["EP_ONLY"]["windows"]["full"]["net"]
    for key in RULES:
        if not isclose(expected[key], accounts[key]["base"]["net"], abs_tol=1e-10):
            raise ValueError(f"{key} 同起点与已校准研究不一致")


def summarize(rows):
    windows = [row for row in rows if row["kind"] == "year"]
    if not windows:
        raise ValueError("缺少完整十二个月窗口")
    summary = {}
    for key in RULES:
        summary[key] = {}
        for case in replay.CASES:
            metrics = [row["accounts"][key][case] for row in windows]
            nets = [m["net"] for m in metrics]
            wins = {ref: sum(v > row["references"][ref] for v, row in zip(nets, windows, strict=True))
                    for ref in windows[0]["references"]}
            summary[key][case] = dict(count=len(nets), losses=sum(net < 0 for net in nets), wins=wins,
                                      minimum=min(nets), maximum=max(nets), median=median(nets),
                                      pending=sum(m["pending"] > 0 for m in metrics),
                                      worstDrawdown=min(m["drawdown"] for m in metrics))
    return summary


def identity(original, reviewed, styles):
    return dict(version=VERSION, original=original["digest"], reviewed=reviewed["digest"], styles=styles["digest"])


def folder(root, through, *, prior=False):
    return results.location(root, through, prior=prior) / VERSION


def read(root, through, original, reviewed, styles, *, prior=False):
    directory = folder(root, through, prior=prior)
    path = directory / "report.json"
    if not path.exists() and not path.is_symlink():
        return None
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024**2:
        raise ValueError("多起点档案无效")
    saved = sealed.read(path, identity(original, reviewed, styles))
    result = saved["result"]
    dates = original["study"]["dates"]
    rows = result["launches"]
    for row, (kind, a, b) in zip(rows, launches(dates), strict=True):
        if (row["kind"] != kind or row["signal"] != dates[a] or row["start"] != dates[a + 1]
                or row["end"] != dates[b] or row["days"] != b - a):
            raise ValueError("多起点复验交易日错位")
        proof = row["proof"]
        if len(proof) != 64 or set(proof) - set("0123456789abcdef"):
            raise ValueError("多起点账本校验码无效")
        ledger = directory / (proof + ".json.gz")
        if (ledger.is_symlink() or not ledger.is_file() or ledger.stat().st_size > 32 * 1024**2
                or archive.fingerprint(ledger.read_bytes()) != proof):
            raise ValueError("多起点账本不能核验")
    if result["summary"] != summarize(rows):
        raise ValueError("多起点汇总与独立账户不一致")
    return dict(result, digest=saved["digest"], **saved["identity"])


def run(root):
    through = protocol.END
    original = results.read(root, through)
    reviewed = results.read(root, through, reviewed=True)
    styles = style_funds.read(root, through, original) if original else None
    if not reviewed or not styles or reviewed["study"]["supplement"]["originalDigest"] != original["digest"]:
        raise ValueError("需要已核验的原研究、公告校准和风格对照")
    tape = cash_notices.corrected(market.load(root, through))
    if archive.fingerprint(archive.canonical(tape.sources)) != reviewed["study"]["coverage"]["inputDigest"]:
        raise ValueError("日包、估值或校准来源与原复验不一致")
    offset = tape.days.index(protocol.FIRST_SIGNAL)
    study = original["study"]
    dates = study["dates"]
    if list(tape.days[offset:]) != dates:
        raise ValueError("交易日与原研究不一致")
    paths = {"000300": study["index"], "510300": study["passive"], **styles["curves"]}
    directory = folder(root, through)
    samples = frames(tape)
    columns = {code: i for i, code in enumerate(tape.codes)}
    rows = []
    for kind, a, b in launches(dates):
        accounts, evidence = launch(tape, samples, columns, a + offset, b + offset)
        if kind == "full":
            crosscheck(accounts, reviewed)
        content = gzip.compress(archive.canonical(evidence), compresslevel=4, mtime=0)
        proof = archive.fingerprint(content)
        archive.publish(directory / (proof + ".json.gz"), content)
        references = {code: statistics.change(values, a, b) for code, values in paths.items()}
        rows.append(dict(signal=dates[a], start=dates[a + 1], end=dates[b], days=b - a, kind=kind,
                         accounts=accounts, references=references, proof=proof))
        if kind != "year" or len(rows) % 10 == 0:
            LOG.info("已核对 %d 个区间，最近起点 %s", len(rows), dates[a])
    material = dict(launches=rows, summary=summarize(rows),
                    cases={key: dict(capital=v[0], friction=v[1], delay=v[2]) for key, v in replay.CASES.items()})
    sealed.publish(directory / "report.json", identity(original, reviewed, styles), datetime.now(archive.ZONE), material)
    return read(root, through, original, reviewed, styles)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="从独立现金账户重复核对完整年度、留出和全期")
    parser.add_argument("--root", type=Path, default=Path("data"))
    logging.basicConfig(level=logging.INFO)
    result = run(parser.parse_args().root)
    print(result["digest"])
    for k, cases in result["summary"].items():
        print(k, cases["base"])
