"""Local pre-open score receipts. Never submit orders, start jobs or accept a caller-supplied clock."""
import asyncio
from calendar import monthrange
from datetime import date, datetime, time, timedelta
import inspect
from pathlib import Path

from ..forecast.trading_calendar import next_session, previous_session
from ..paper import cross_experiment_archive as sealed, engine
from ..research_calendar import FIRST as HISTORY_START, sessions
from . import analysis, archive, execution, ledger, market, protocol, replay, results, signals
from . import starts, statistics, style_funds

VERSION = "forward-v2"
FIRST = date(2026, 12, 31)
PRIMARY, SECONDARY = "EP_ONLY", "L4"
TARGET = "512890"


def now():
    return datetime.now(archive.ZONE)


def folder(root):
    return results.location(root, protocol.END) / VERSION


def window(day):
    end = day.replace(day=monthrange(day.year, day.month)[1])
    if day < FIRST or previous_session(end + timedelta(days=1)) != day:
        raise ValueError("需要已核验的月末最后交易日")
    following = next_session(day)
    if not following:
        raise ValueError("等待交易所下一年度日历核验")
    return (datetime.combine(day, time(15), archive.ZONE),
            datetime.combine(following, time(9, 15), archive.ZONE))


def slot(at):
    local = at.astimezone(archive.ZONE)
    day = previous_session(local.date() + timedelta(days=int(local.time() >= time(15))))
    if not day or day < FIRST:
        raise ValueError("尚未到首个信号收盘或日历缺失")
    start, limit = window(day)
    if not start <= local < limit:
        raise ValueError("超过开盘前留样期限，不能回填")
    return day


def method():
    # Keep unrelated edits to the shared paper engine out of this research identity.
    modules = (signals, execution, ledger)
    functions = (engine.money, engine.trading_lot, replay.Portfolio, starts.monthly_scores, starts.frames,
                 starts.launch, market.decode, market.actions, statistics.month_points, statistics.paired_tests,
                 analysis.wealth, analysis.performance, statistics.change, statistics.drawdown, style_funds.series)
    source = [Path(m.__file__).read_text(encoding="utf-8") for m in modules]
    source.append(Path(__file__).read_text(encoding="utf-8"))
    source.append(Path(__file__).with_name("forward.py").read_text(encoding="utf-8"))
    return sealed.digest(source + [inspect.getsource(f) for f in functions])


def identity(launches):
    return dict(version=VERSION, baseline=launches["digest"], method=method(), first=str(FIRST))


def rules():
    start, limit = window(FIRST)
    return dict(primary=PRIMARY, secondary=SECONDARY, controls=["L1", "DOWNSIDE"], target=TARGET,
                references=["000300", style_funds.CONTROL, *style_funds.FUNDS], minMonths=statistics.MIN_MONTHS,
                start=start.isoformat(), cutoff=limit.isoformat(), slots=signals.SLOTS, buffer=signals.BUFFER,
                weight=signals.WEIGHT, cases={key: list(case) for key, case in replay.CASES.items()},
                block=statistics.BLOCK, iterations=statistics.ITERATIONS,
                commission=execution.COMMISSION_RATE, minimumFee=execution.MIN_COMMISSION, slippage=execution.SLIPPAGE)


def read(path, key):
    if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_size > 2 * 1024**2)):
        raise ValueError("前向研究文件无效")
    saved = sealed.read(path, key)
    if saved:
        stamp = datetime.fromisoformat(saved["createdAt"])
        if stamp.tzinfo is None or stamp > now():
            raise ValueError("研究时间缺少时区或晚于本机时钟")
    return saved


def registration(root, launches, *, freeze=False):
    path = folder(root) / "registration.json"
    if not freeze and not path.exists() and not path.is_symlink():
        return None
    key, settings = identity(launches), rules()
    saved = read(path, key)
    opening = datetime.fromisoformat(settings["start"])
    if freeze and not saved:
        at = now()
        if at >= opening:
            raise ValueError("首个信号已收盘，不能倒签登记")
        saved = sealed.publish(path, key, at, settings)
    if not saved or saved["result"] != settings or datetime.fromisoformat(saved["createdAt"]) >= opening:
        raise ValueError("冻结的规则、时间或成本参数不一致")
    return saved


def warm_days(day):
    days = tuple(sessions(max(HISTORY_START, day - timedelta(days=150)), day))[-61:]
    if len(days) != 61 or days[-1] != str(day):
        raise ValueError("月末信号缺少预热行情")
    return days


async def collect(root, days, anchors):
    (root / archive.FOLDER).mkdir(parents=True, exist_ok=True)
    source = archive.TdxDailyPackageService(root / archive.FOLDER / "batches", a_shares_only=True)
    archive.quotes(root, days, source)
    http = archive.ProviderHttpClient(timeout_seconds=16, minimum_interval_seconds=.55)
    try:
        await archive.valuations(root, http, anchors)
    finally:
        await http.aclose()


def closing_tape(root, day, *, download=False):
    days = warm_days(day)
    # Following is only a calendar boundary. Its price is neither loaded nor requested.
    anchors = (str(day), str(window(day)[1].date()))
    if download:
        asyncio.run(collect(root, days, anchors))
    ratios, values = market.valuations(root, anchors)
    keys, bars, index, passive, hashes = market.prices(root, days)
    return market.Tape(days, keys, bars, index, passive, {}, ratios, dict(packages=hashes, valuations=values))


def snapshot(tape, i, sample):
    day, history = tape.days[i], tape.days[i - 60:i + 1]
    if history != warm_days(date.fromisoformat(day)):
        raise ValueError("留样交易日不连续")
    frame, prices, scores = sample
    eligible = frame.codes.tolist()
    packages = {d: tape.sources["packages"][d] for d in history}
    scorecards = {k: {code: float(v) for code, v in zip(eligible, scores[k], strict=True)} for k in starts.RULES}
    return dict(day=day, eligible=len(eligible), packages=sealed.digest(packages),
                values=tape.sources["valuations"][day], prices=sealed.digest(prices),
                scores={key: sealed.digest(values) for key, values in scorecards.items()})


def receipt(root, frozen, day, *, publish=None):
    path = folder(root) / "captures" / f"{day}.json"
    key = dict(registration=frozen["digest"], signal=str(day))
    saved = read(path, key)
    if publish is not None:
        at = now()
        if day != slot(at):
            raise ValueError("准备数据期间已跨留样窗口")
        saved = sealed.publish(path, key, at, publish)
    if saved:
        stamp = datetime.fromisoformat(saved["createdAt"])
        if (slot(stamp) != day or saved["result"]["day"] != str(day)
                or stamp < datetime.fromisoformat(frozen["createdAt"])):
            raise ValueError("留样时间与信号日不一致")
    return saved


def capture(root, frozen, *, download=False):
    day = slot(now())
    tape = closing_tape(root, day, download=download)
    i = len(tape.days) - 1
    material = snapshot(tape, i, starts.monthly_scores(tape, i))
    return receipt(root, frozen, day, publish=material)
