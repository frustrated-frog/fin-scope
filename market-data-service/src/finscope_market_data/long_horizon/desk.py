"""Read-only comparison to the original execution archives, including failures and idle books."""
from collections import OrderedDict
from contextlib import closing
from copy import deepcopy
from hashlib import sha256
from datetime import date
import json
from math import isfinite
import sqlite3
from statistics import median
from threading import Lock

from . import results
from .archive import verified_files
from .protocol import END

_LIMIT = 200
_PERIODS = ("development", "holdout")
_SOURCES = ("execution", "targetExecution", "dailyExecution")


def number(value):
    if type(value) not in (float, int) or not isfinite(value):
        raise ValueError("无效执行指标")
    return value


def curve_key(window, net):
    """Identify equal dated strategy wealth, ignoring any different comparison trades."""
    curve = window.get("curve")
    if not isinstance(curve, list) or not curve or len(curve) != window["days"]:
        return None
    try:
        values = [(date.fromisoformat(r[0]).isoformat(), float(number(r[1]))) for r in curve]
        if (values[0][0] != window["start"] or values[-1][0] != window["end"]
                or any(a[0] >= b[0] for a, b in zip(values, values[1:]))
                or any(v < 0 for _, v in values) or abs(values[-1][1] - 1 - net) > 1e-7):
            return None
        path = [float(window["capital"]), float(window["benchmark"]), values]
        return sha256(json.dumps(path).encode()).hexdigest()
    except (TypeError, IndexError, KeyError, OverflowError, ValueError):
        return None


def side(window):
    if not isinstance(window, dict) or not isinstance(window.get("strategy"), dict):
        raise ValueError("缺少分段执行")
    stock, control = window["strategy"], window.get("control")
    capital = number(window["capital"])
    start, end = date.fromisoformat(window["start"]), date.fromisoformat(window["end"])
    days, fills, fees = number(window["days"]), number(stock["fills"]), number(stock["fees"])
    if (start > end or not 0 < days <= (end - start).days + 1 or capital <= 0 or fees < 0
            or type(fills) is not int or fills < 0):
        raise ValueError("无效执行窗口")
    net = number(stock["net"])
    targets = stock.get("targets")
    return dict(start=str(start), end=str(end), days=days, capital=capital, net=net,
                targets=targets if type(targets) is int and targets >= 0 else None,
                path=curve_key(window, net) if fills else None,
                fees=fees, feeRate=fees / capital, fills=fills, benchmark=number(window["benchmark"]),
                control=number(control["net"]) if isinstance(control, dict) and control.get("net") is not None else None,
                exposure=number(stock["meanExposure"]) if stock.get("meanExposure") is not None else None,
                drawdown=-abs(number(stock["maximumDrawdown"])) if stock.get("maximumDrawdown") is not None else None,
                pending=bool(stock.get("unresolvedActionDays") or stock.get("staleMarks") or stock.get("missingRaw")))


def extract(job, raw):
    result = json.loads(raw)
    studies = result.get("studies") if isinstance(result, dict) else None
    if not isinstance(studies, dict):
        return []
    rows = []
    for key, study in studies.items():
        if not isinstance(study, dict):
            continue
        for source in _SOURCES:
            trial = study.get(source)
            if not isinstance(trial, dict):
                continue
            try:
                phases = {phase: side(trial[phase]) for phase in _PERIODS}
            except (KeyError, TypeError, ValueError):
                continue
            if phases["development"]["end"] >= phases["holdout"]["start"]:
                continue
            rows.append(dict(job=job, family=key, name=str(study.get("name") or key)[:96], source=source, **phases))
            break
    return rows


def distinct(rows, phase):
    """Retain all attempts. For identical paths use the latest eligible job once."""
    seen, selected = {}, []
    for row in rows:
        point = row[phase]
        key = point.pop("path")
        if not key or point["pending"]:
            point["distinct"] = False
        elif key in seen:
            point.update(distinct=False, sameAs=seen[key])
        else:
            seen[key] = row["job"]
            point["distinct"] = True
            selected.append(point)
    longer = [p for p in selected if p["days"] > 20]

    def wins(points):
        return sum(p["net"] > max(0, p["benchmark"]) for p in points)

    return dict(count=len(selected), wins=wins(selected), longer=len(longer), longerWins=wins(longer),
                noTargets=sum(not r[phase]["fills"] and r[phase]["targets"] == 0 for r in rows))


def describe(rows):
    return dict(count=len(rows), intervals=len({(r["start"], r["end"]) for r in rows}),
                losses=sum(r["net"] < 0 for r in rows), idle=sum(not r["fills"] for r in rows),
                belowIndex=sum(r["net"] < r["benchmark"] for r in rows),
                lossesWithoutFees=sum(r["net"] + r["feeRate"] < 0 for r in rows),
                pending=sum(r["pending"] for r in rows), short=sum(r["days"] <= 20 for r in rows),
                medianDays=median(r["days"] for r in rows) if rows else None,
                medianNet=median(r["net"] for r in rows) if rows else None,
                medianFees=median(r["feeRate"] for r in rows) if rows else None)


_EXTRACTS = OrderedDict()
_EXTRACT_LOCK = Lock()


def archived_rows(job, raw):
    """SQLite still determines membership and content. Only small summaries survive the request."""
    key = job, sha256(raw).digest()
    with _EXTRACT_LOCK:
        saved = _EXTRACTS.get(key)
        if saved is not None:
            _EXTRACTS.move_to_end(key)
    if saved is not None:
        return deepcopy(saved)
    rows = extract(job, raw)
    if len(rows) <= 32:
        with _EXTRACT_LOCK:
            _EXTRACTS[key] = deepcopy(rows)
            if len(_EXTRACTS) > _LIMIT:
                _EXTRACTS.popitem(last=False)
    return rows


def from_db(db):
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"paper_job", "paper_walk_result"} <= tables:
        return [], 0, False
    sql = """SELECT j.id,CAST(w.result AS BLOB) FROM paper_job j LEFT JOIN paper_walk_result w ON w.job=j.id
        WHERE j.state='DONE' AND json_valid(j.request)
        AND json_extract(j.request,'$.crossSection')=1 AND json_extract(j.request,'$.dynamicUniverse')=1
        AND json_extract(j.request,'$.direction.pool')='MARKET_DAILY' ORDER BY j.id DESC LIMIT ?"""
    rows, skipped = [], 0
    for n, (job, raw) in enumerate(db.execute(sql, (_LIMIT + 1,))):
        if n == _LIMIT:
            return rows, skipped, True
        try:
            parsed = archived_rows(job, raw) if raw else []
        except (ValueError, TypeError, OverflowError, RecursionError):
            parsed = []
        if not parsed:
            skipped += 1
        rows.extend(parsed)
    return rows, skipped, False


def archive(path):
    rows, skipped, truncated = [], 0, False
    if path.is_file():
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
            db.execute("BEGIN")
            rows, skipped, truncated = from_db(db)
    summary = {phase: dict(describe([r[phase] for r in rows]), distinct=distinct(rows, phase)) for phase in _PERIODS}
    return dict(rows=rows, summary=summary, skipped=skipped, truncated=truncated, jobLimit=_LIMIT)


def add_quality(root, record):
    from . import quality_archive, quality_attribution, quality_followup, quality_review, quality_stress
    baseline, dates = record["cashStarts"], record["study"]["dates"]
    try:
        initial = quality_archive.read(root, baseline, dates)
        if not initial:
            return
        current = quality_review.public(root, baseline, dates, initial)
        record["qualityGrowth"] = current
    except (KeyError, OSError, ValueError, TypeError, IndexError):
        record["qualityError"] = "财报、估值或质量成长账本未通过核验，已保留原研究"
        return
    if not current.get("cashReview"):
        return
    try:
        followup = quality_followup.read(root, current, baseline, dates)
        if not followup:
            return
        current["followup"] = followup
        breakdown = quality_attribution.read(root, baseline, current, followup)
        if breakdown:
            current["attribution"] = breakdown
            stress = quality_stress.read(root, baseline, current, breakdown)
            if stress:
                current["cashStress"] = stress
    except (KeyError, OSError, ValueError, TypeError, IndexError):
        current["diagnosticError"] = "部分缺数、换股或压力证据与已核验账本不符，仅显示通过核对的结果"


@verified_files()
def report(path, through=END, *, prior=False, inline_income=True, section=None):
    """An explicit desk page reads only its own large attachments. Full exports keep all proofs."""
    if section not in (None, "overview", "quality", "earlier", "archive") or section and inline_income:
        raise ValueError("未知跨年检验分页或与离线导出冲突")
    record = results.read(path.parent, through, prior=prior)
    if not record and not prior:
        record = results.read(path.parent, through, prior=True)
        prior = bool(record)
    if record:
        from . import style_funds
        try:
            styles = style_funds.read(path.parent, through, record, prior=prior)
            if styles:
                record["styleFunds"] = styles
        except (KeyError, OSError, ValueError, TypeError):
            record["styleError"] = "风格参照未通过核验，原检验不变"
        try:
            reviewed = results.read(path.parent, through, reviewed=True, prior=prior)
            if reviewed:
                from .notice_review import public
                record["supplement"] = public(record, reviewed)
        except (KeyError, ValueError, TypeError):
            record["supplementError"] = "事后诊断未通过校验，仅展示原始封存结果"
        if "supplement" in record and "styleFunds" in record:
            from . import starts
            try:
                launches = starts.read(path.parent, through, record, record["supplement"], record["styleFunds"],
                                       prior=prior)
                if launches:
                    record["cashStarts"] = launches
            except (KeyError, OSError, ValueError, TypeError):
                record["startsError"] = "多起点账户未通过核验，已保留其他复验结果"
        if through == END and not prior and "cashStarts" in record:
            from . import early_public, earnings_check, earnings_public, factor_public, forward, forward_preflight, income_public
            factor_public.attach(path.parent, record, inline_income)
            if section in (None, "quality"):
                add_quality(path.parent, record)
            try:
                if inline_income:
                    breadth = earnings_public.read(path.parent, record["styleFunds"])
                    if breadth:
                        record["earningsBreadth"] = breadth
                elif earnings_public.available(path.parent):
                    record["earningsBreadthDeferred"] = True
            except (KeyError, OSError, ValueError, TypeError, IndexError, ArithmeticError):
                record["earningsBreadthError"] = "盈利扩散的原始数据或证据核验失败，其他研究仍可查阅"
            try:
                if inline_income:
                    income = income_public.public(path.parent, record["styleFunds"])
                    if income:
                        record["incomeStrength"] = income
                elif income_public.available(path.parent):
                    # The full offline export exceeds the shared 2 MiB RPC response limit.
                    record["incomeDeferred"] = True
            except (KeyError, OSError, ValueError, TypeError, IndexError, ArithmeticError):
                record["incomeError"] = "派现强度的行情、账本或估值复核不一致，其他研究仍可查阅"
            try:
                earlier = early_public.public(path.parent) if section in (None, "earlier") else None
                if earlier:
                    record["earlier"] = earlier
            except (KeyError, OSError, ValueError, TypeError, IndexError):
                record["earlierError"] = "早期交易日、持仓或归因与档案不符，已保留五年研究"
            try:
                checks = earnings_check.read(path.parent, record["cashStarts"])
                if checks:
                    record["earningsCheck"] = checks
            except (KeyError, OSError, ValueError, TypeError):
                record["earningsError"] = "简化规则诊断与原多起点账本不符，已暂停展示该诊断"
            try:
                status = forward.report(path.parent, record["cashStarts"])
                if status:
                    record["forward"] = forward_preflight.preview(path.parent, status)
            except (KeyError, OSError, ValueError, TypeError, IndexError):
                record["forwardError"] = "前向登记、交易日历或留样核验失败，未计入前向样本"
    response = dict(status="READY" if record else "NOT_RUN", through=str(through), **(record or {}))
    if section:
        response["horizonSection"] = section
    if not record or section in (None, "archive"):
        response["archive"] = archive(path)
    return response


if __name__ == "__main__":
    import argparse
    from pathlib import Path
    from ..forecast.calendar_update import restore

    parser = argparse.ArgumentParser(description="向本地离线查看器导出已校验的研究摘要")
    parser.add_argument("--through", type=date.fromisoformat, default=END)
    parser.add_argument("--prior", action="store_true", help="只查看分币修复前的原始研究")
    options = parser.parse_args()
    restore(Path("data"))
    exported = report(Path("data/paper-trading.db"), options.through, prior=options.prior)
    if exported["status"] != "READY":
        parser.error("没有相应截止日的完整归档")
    print(json.dumps(exported, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
