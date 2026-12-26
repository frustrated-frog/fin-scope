"""Manual monthly validation of previously sealed scores, separate from the paper engine and its jobs."""
import argparse
import asyncio
from datetime import date, datetime, timedelta
import gzip
import json
from pathlib import Path

from ..forecast import calendar_update
from ..forecast.trading_calendar import previous_session
from ..paper import cross_experiment_archive as sealed
from ..research_calendar import sessions
from . import archive, forward_inputs as inputs, market, notice_review, protocol, results, starts, statistics, style_funds


def load_baseline(root):
    original = results.read(root)
    reviewed = results.read(root, reviewed=True)
    if not original or not reviewed:
        raise ValueError("缺少原始与公告校准档案")
    supplement = notice_review.public(original, reviewed)
    through = protocol.END
    styles = style_funds.read(root, through, original)
    launches = starts.read(root, through, original, supplement, styles) if styles else None
    if not launches:
        raise ValueError("请先核验历史多起点研究")
    return launches


def closing_days(through):
    if through <= inputs.FIRST or through > inputs.now().date():
        raise ValueError("需要首个信号之后已收盘的完整月份")
    start, _ = inputs.window(through)
    if inputs.now() < start:
        raise ValueError("尚未收盘")
    return inputs.warm_days(inputs.FIRST) + tuple(sessions(inputs.FIRST + timedelta(days=1), through))


def market_tape(root, through, days):
    entries, notices = market.actions(root, through, days, first_year=inputs.FIRST.year + 1)
    ratios, values = market.valuations(root, days[60:])
    keys, bars, index, passive, packages = market.prices(root, days)
    return market.Tape(days, keys, bars, index, passive, entries, ratios,
                       dict(packages=packages, distributions=notices, valuations=values))


def audit(root, frozen, tape, samples):
    checks = []
    for i, sample in samples.items():
        day = tape.days[i]
        saved = inputs.receipt(root, frozen, date.fromisoformat(day))
        result = inputs.snapshot(tape, i, sample)
        state = "MISSING" if not saved else "MATCH" if result == saved["result"] else "CHANGED"
        checks.append(dict(day=day, state=state, receipt=saved["digest"] if saved else None))
    return checks


def comparison(dates, evidence, funds, verified):
    points = statistics.month_points(dates[1:])
    family = (inputs.PRIMARY, inputs.SECONDARY)
    differences = {}
    for key in family:
        base = evidence[key]["base"]
        nav = [base["capital"]] + [row["equity"] for row in base["curve"]]
        differences[key] = [statistics.change(nav, a, b) - statistics.change(funds[inputs.TARGET], a, b)
                            for a, b in zip(points, points[1:])]
    # A single pre-specified first look, not a fresh significance test at every month-end.
    n = statistics.MIN_MONTHS
    tests = None
    if verified and len(points) > n:
        tests = statistics.paired_tests({k: v[:n] for k, v in differences.items()}, family=family)
    return dict(months=len(points) - 1, excess=differences, firstReview=tests)


def evaluate(root, frozen, through, *, download=False):
    days = closing_days(through)
    if download:
        asyncio.run(archive.collect(root, through, "all"))
    tape = market_tape(root, through, days)
    samples = starts.frames(tape, first=str(inputs.FIRST))
    checks = audit(root, frozen, tape, samples)
    offset = days.index(str(inputs.FIRST))
    dates = days[offset:]
    columns = {code: i for i, code in enumerate(tape.codes)}
    accounts, evidence = starts.launch(tape, samples, columns, offset, len(days) - 1)
    study = dict(dates=dates, passive=tape.passive[offset:])
    styles = style_funds.series(root, dict(study=study, evidence=dict(sources=tape.sources)))
    paths = {"000300": tape.index[offset:], "510300": study["passive"], **styles}
    references = {code: statistics.change(path, 0, -1) for code, path in paths.items()}
    matched = all(row["state"] == "MATCH" for row in checks)
    pending = any(c["pending"] for cases in accounts.values() for c in cases.values())
    stats = comparison(dates, evidence, styles, matched and not pending)
    if not checks or len(checks) != stats["months"]:
        raise ValueError("信号与完整月份未对齐")
    payload = dict(sources=tape.sources, accounts=evidence, funds=styles)
    book = gzip.compress(archive.canonical(payload), compresslevel=4, mtime=0)
    proof = archive.fingerprint(book)
    directory = inputs.folder(root) / "reviews"
    archive.publish(directory / (proof + ".json.gz"), book)
    result = dict(through=str(through), start=dates[1], checks=checks, proof=proof, accounts=accounts,
                  references=references, pending=pending, mode="SCORES_VERIFIED" if matched else "REPLAY_ONLY", **stats)
    key = dict(registration=frozen["digest"], through=str(through))
    return sealed.publish(directory / f"{through}.json", key, inputs.now(), result)


def latest(root, frozen, stamps):
    directory = inputs.folder(root) / "reviews"
    path = max(directory.glob("*.json"), default=None)
    if not path:
        return None
    days = closing_days(date.fromisoformat(path.stem))
    saved = inputs.read(path, dict(registration=frozen["digest"], through=path.stem))
    result = saved["result"]
    proof = result["proof"]
    if len(proof) != 64 or set(proof) - set("0123456789abcdef"):
        raise ValueError("前向账本摘要无效")
    book = directory / (proof + ".json.gz")
    if (book.is_symlink() or not book.is_file() or book.stat().st_size > 64 * 1024**2 or
            archive.fingerprint(book.read_bytes()) != proof):
        raise ValueError("前向账本校验失败")
    signals = protocol.signals(days[60:])
    if (result["months"] != len(signals) or result["through"] != path.stem
            or datetime.fromisoformat(saved["createdAt"]) < inputs.window(date.fromisoformat(path.stem))[0]):
        raise ValueError("前向核验期间无效")
    for row, day in zip(result["checks"], signals, strict=True):
        if row["day"] != day or row["receipt"] != stamps.get(day):
            raise ValueError("留样档案与月末核验不符")
    return dict(result, digest=saved["digest"])


def report(root, launches):
    frozen = inputs.registration(root, launches)
    if not frozen:
        return None
    at, day, stamps, missed, upcoming = inputs.now(), inputs.FIRST, {}, [], None
    while day:
        try:
            opening, cutoff = inputs.window(day)
        except ValueError:
            break
        saved = inputs.receipt(root, frozen, day)
        if saved:
            stamps[str(day)] = saved["digest"]
        elif at >= cutoff:
            missed.append(str(day))
        else:
            upcoming = dict(day=str(day), start=opening.isoformat(), cutoff=cutoff.isoformat(), open=at >= opening)
            break
        month = day.month + 1
        after = date(day.year + month // 12, month % 12 + 1, 1)
        day = previous_session(after)
    return dict(rules=frozen["result"], registered=frozen["createdAt"], digest=frozen["digest"],
                upcoming=upcoming, captured=len(stamps), missed=missed, latest=latest(root, frozen, stamps))


def main():
    parser = argparse.ArgumentParser(description="独立登记、盘后留样与整月复核。无定时任务，无账户或交易权限。")
    parser.add_argument("--root", type=Path, default=Path("data"))
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--freeze", action="store_true", help="在首次信号收盘前登记")
    action.add_argument("--capture", action="store_true", help="仅限当前月末收盘到下次开盘前")
    action.add_argument("--evaluate", type=date.fromisoformat, help="指定已收盘的月末交易日")
    parser.add_argument("--collect", action="store_true", help="显式允许下载缺失数据")
    options = parser.parse_args()
    if options.collect and not (options.capture or options.evaluate):
        parser.error("仅留样或结算时可显式采集")
    root = options.root
    calendar_update.restore(root)
    baseline = load_baseline(root)
    frozen = inputs.registration(root, baseline, freeze=options.freeze)
    if not frozen:
        parser.error("该研究尚未登记")
    if options.capture:
        inputs.capture(root, frozen, download=options.collect)
    if options.evaluate:
        evaluate(root, frozen, options.evaluate, download=options.collect)
    print(json.dumps(report(root, baseline), ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
