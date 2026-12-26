"""Post-selection falsification checks for the simple earnings-yield hypothesis. No model selection."""
import argparse
from collections import Counter
from datetime import datetime
import gzip
from math import isclose
from pathlib import Path

import numpy as np

from ..paper import cross_experiment_archive as sealed
from . import analysis, archive, cash_notices, market, notice_review, protocol, replay, results, signals
from . import starts, statistics, style_funds, verify

VERSION = "earnings-checks-v1"
WEIGHTS = {"L1": 0., "W25": .25, "EP_ONLY": .5, "W75": .75, "VALUE": 1.}
MISSING = ("LOW", "HIGH")
PAIRED = ("ALIGNED", "LAG")
CASES = (*WEIGHTS, *MISSING, *PAIRED)
FUND = "512890"


def variations(frame, values, quiet, previous):
    earnings, _ = signals.value_components(frame.codes, values)
    pe = np.asarray([values.get(code, (None, None))[0] for code in frame.codes], dtype=float)
    missing = ~np.isfinite(pe) | (pe == 0)
    scores = {k: (1 - w) * quiet + w * earnings for k, w in WEIGHTS.items()}
    for key, extreme in zip(MISSING, (0., 1.), strict=True):
        scores[key] = (quiet + np.where(missing, extreme, earnings)) / 2
    if previous is not None:
        stale, _ = signals.value_components(frame.codes, previous)
        scores["ALIGNED"] = scores["EP_ONLY"]
        scores["LAG"] = (quiet + stale) / 2
    return scores, set(frame.codes[missing])


def frames(tape):
    previous = None
    data = {}
    for i, (frame, prices, ranks) in starts.frames(tape).items():
        current = tape.valuations[tape.days[i]]
        scores, missing = variations(frame, current, ranks["L1"], previous)
        data[i] = frame, prices, scores, missing
        previous = current
    return data


def backtest(tape, samples, family, first):
    if first not in samples or not family:
        raise ValueError("缺少起步信号或规则")
    columns = {code: i for i, code in enumerate(tape.codes)}
    cases = {key: replay.Portfolio(key) for key in family}
    counts = Counter()
    for i in range(first, len(tape.days)):
        if i > first:
            for path in cases.values():
                path.account.step(tape, columns, i, path.orders.pop(i, ()))
        if i not in samples:
            continue
        frame, prices, scores, missing = samples[i]
        for key, path in cases.items():
            if key not in scores:
                raise ValueError("无法取得滞后估值，必须推迟双方起点")
            targets = signals.ranks(frame, scores[key], path.account.positions)
            counts[key] += len(missing.intersection(targets))
            path.schedule(i, tape.days[i], targets, prices)
    rows, proof = {}, {}
    for key, path in cases.items():
        book = path.account
        data = dict(capital=path.capital, orders=book.events, curve=book.curve,
                    contributions=book.contributions, selections=path.selections)
        verify.account(data, tape, first)
        nav = analysis.wealth(path)
        metrics = analysis.performance(path, 0, len(nav) - 1, nav)
        leaders = analysis.attribution(path, 0, len(nav) - 1, path.capital)["leaders"]
        rows[key] = dict(metrics, missingSelections=counts[key], months=len(path.selections),
                         basisGaps=analysis.totals(book.curve)["basisGaps"],
                         withoutLeaders=metrics["net"] - sum(item["contribution"] for item in leaders))
        proof[key] = data
    return rows, proof


def compare(tape, samples, launches, styles, dates):
    intervals, books = {}, {}
    for kind in ("full", "holdout"):
        start = next(row for row in launches["launches"] if row["kind"] == kind)
        first = tape.days.index(start["signal"])
        aligned = next(i for i in samples if i >= first and "LAG" in samples[i][2])
        rows, proof = backtest(tape, samples, (*WEIGHTS, *MISSING), first)
        pair, lagged = backtest(tape, samples, PAIRED, aligned)
        for key in ("L1", "EP_ONLY"):
            if not isclose(start["accounts"][key]["base"]["net"], rows[key]["net"], abs_tol=1e-10):
                raise ValueError("简化规则与原多起点账户不一致")
        if aligned == first and pair["ALIGNED"] != rows["EP_ONLY"]:
            raise ValueError("滞后对照与相同起点的主账户不一致")
        paired_start = tape.days[aligned]
        paired_fund = statistics.change(styles["curves"][FUND], dates.index(paired_start), -1)
        intervals[kind] = dict(signal=start["signal"], start=start["start"], end=start["end"],
                               pairedStart=tape.days[aligned + 1], pairedFund=paired_fund,
                               fund=start["references"][FUND], rows={**rows, **pair})
        books[kind] = {**proof, **lagged}
    return intervals, books


def folder(root):
    return results.location(root, protocol.END) / VERSION


def identity(launches):
    return dict(version=VERSION, baseline=launches["digest"], target=FUND)


def read(root, launches):
    directory = folder(root)
    path = directory / "report.json"
    if not path.exists() and not path.is_symlink():
        return None
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 256 * 1024:
        raise ValueError("简化规则诊断档案无效")
    saved = sealed.read(path, identity(launches))
    study = saved["result"]
    proof = study["proof"]
    if len(proof) != 64 or set(proof) - set("0123456789abcdef"):
        raise ValueError("简化规则账本摘要无效")
    ledger = directory / (proof + ".json.gz")
    if (ledger.is_symlink() or not ledger.is_file() or ledger.stat().st_size > 32 * 1024**2
            or archive.fingerprint(ledger.read_bytes()) != proof):
        raise ValueError("简化规则诊断账本已变更")
    for kind in ("full", "holdout"):
        row = study["intervals"][kind]
        if (set(row["rows"]) != set(CASES) or not row["start"] <= row["pairedStart"] <= row["end"]
                or row["rows"]["ALIGNED"]["months"] != row["rows"]["LAG"]["months"]):
            raise ValueError("简化规则诊断区间错位")
    return dict(study, digest=saved["digest"], **saved["identity"])


def run(root):
    end = protocol.END
    original = results.read(root)
    reviewed = results.read(root, reviewed=True)
    if not original or not reviewed:
        raise ValueError("请先复核原账本及公告")
    supplement = notice_review.public(original, reviewed)
    styles = style_funds.read(root, end, original)
    launches = starts.read(root, end, original, supplement, styles) if styles else None
    if not launches:
        raise ValueError("请先完成多起点研究")
    tape = cash_notices.corrected(market.load(root, end))
    if sealed.digest(tape.sources) != reviewed["study"]["coverage"]["inputDigest"]:
        raise ValueError("资料已变化，无法核对")
    intervals, books = compare(tape, frames(tape), launches, styles, original["study"]["dates"])
    content = gzip.compress(archive.canonical(books), compresslevel=4, mtime=0)
    proof = archive.fingerprint(content)
    directory = folder(root)
    archive.publish(directory / (proof + ".json.gz"), content)
    sealed.publish(directory / "report.json", identity(launches), datetime.now(archive.ZONE),
                   dict(intervals=intervals, proof=proof))
    return read(root, launches)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="简化盈价比的权重、缺失和估值时点复核")
    parser.add_argument("--root", type=Path, default=Path("data"))
    record = run(parser.parse_args().root)
    print(record["digest"])
    for name, group in record["intervals"].items():
        for variant, row in group["rows"].items():
            print(name, variant, row["net"], row["drawdown"], row["missingSelections"], row["pending"])
