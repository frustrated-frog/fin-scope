"""Read-only desk report on main strategies from separate full-market research jobs."""

import json
from datetime import datetime

from . import cross_forward_review as forward
from . import cross_mix as mix
from . import cross_position_ledger as positions
from .cross_enrollment import finite
from .cross_execution import ArchivedTape
from .cross_regime_report import history
from .engine import SHANGHAI, money

MAX_PARTNERS = 32
MAX_FORWARD = 120


def catalog(db, job, second, source, *, pair_only=False):
    """Select the anchor and a bounded peer set. No program source or prompt crosses the desk boundary."""
    rows = db.execute(
        """
        SELECT j.id, j.request->>'$.capital', w.result FROM paper_job j JOIN paper_walk_result w ON w.job=j.id
        WHERE j.state='DONE' AND json_type(j.request,'$.personalStudy') IS NULL
          AND j.request->>'$.direction.pool'='MARKET_DAILY' AND j.request->>'$.portfolioAware'=1
          AND (?=0 OR j.id IN (?,?))
          AND (? != 'forward' OR j.id IN (?,?) OR EXISTS (
              SELECT 1 FROM paper_version v WHERE v.fingerprint GLOB 'cross-section:'||j.id||':*'))
        ORDER BY (j.id=?) DESC, (j.id=?) DESC, j.id DESC LIMIT ?
    """,
        (pair_only, job, second, source, job, second, job, second, MAX_PARTNERS + 1),
    )
    for key, capital, raw in rows:
        for family, study in json.loads(raw).get("studies", {}).items():
            if (
                not study.get("portfolioAware")
                or study.get("family") != family
                or study.get("error")
                or study.get("selection", {}).get("mode") != "MARKET_DAILY"
            ):
                continue
            historical = "daily" if study.get("dailyExecution") else "minute"
            if (source and source != "forward" and source != historical) or (
                source == "forward" and not study.get("versions")
            ):
                continue
            yield (
                {
                    "job": key,
                    "family": family,
                    "name": study["name"],
                    "capital": capital,
                    "source": source or historical,
                },
                study,
            )


def historical(root, info, study):
    source, phase = info["source"], info["phase"]
    execution = study["dailyExecution" if source == "daily" else "execution"]
    days, books, events, opening, levels = history(execution, phase, info["capital"])
    if any(v[0] != 1 or any(not finite(n) or n <= 0 for n in v) for v in (*books, levels)):
        raise ValueError("缺少连续的净值或沪深 300 基准")
    marks, rebuilt = positions.read(root, info["job"], info["family"], phase, execution[phase], events[0])
    equities = [money(n * opening[0]) for n in books[0]]
    return mix.series({**info, "rebuilt": rebuilt}, days, equities, marks, events[0], levels)


def simulated(db, store, info, study, cutoff):
    # Reserve an extra close so a rolling window can retain its actual opening holdings.
    window = forward.settled_window(db, store, info["job"], study, cutoff, window=MAX_FORWARD + 1)
    if not window:
        raise ValueError("等待首次共同结算")
    days, legs, events, opening, levels = window
    main = next(v for v in study["versions"] if not v["control"])
    if main["capital"] != info["capital"]:
        raise ValueError("前向本金与冻结研究不一致")
    marks = {p["at"][:10]: p for p in legs[0]}
    equity = [p["equity"] for p in legs[0]]
    if len(equity) > MAX_FORWARD:
        days, levels, orders = days[1:], levels[1:], events[0][1:]
    else:
        equity.insert(0, opening[0])
        marks[days[0]] = {"holdings": {}, "positionValues": {}, "cash": opening[0], "receivable": 0.0}
        orders = events[0]
    return mix.series({**info, "version": main["id"]}, days, equity, marks, orders, levels)


def read_series(db, lab, info, study, phase, cutoff):
    try:
        if info["source"] == "forward":
            return simulated(db, lab.index_store, {**info, "phase": "forward"}, study, cutoff)
        return historical(lab.path.parent, {**info, "phase": phase}, study)
    except (
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
        OSError,
        ArithmeticError,
        json.JSONDecodeError,
    ) as error:
        raise ValueError("研究账本或收盘持仓不完整") from error


def report(lab, query):
    job, family, phase, source = query.researchJob, query.researchFamily, query.trialPhase, query.trialSource
    second = query.second
    if not job or not family or bool(second) != bool(query.partnerFamily) or job == second:
        raise ValueError("需要选定研究编号和策略类别，比较对象须为另一批次")
    response = {
        "job": job,
        "family": family,
        "phase": phase,
        "source": source,
        "minimum": mix.MIN_DAYS,
        "minActive": mix.MIN_ACTIVE,
        "maxForward": MAX_FORWARD,
        "limit": MAX_PARTNERS,
    }
    cutoff = datetime.now(SHANGHAI)
    matches, blocked = [], []
    with ArchivedTape.read(lab.path) as db:
        db.execute("BEGIN")
        records = list(catalog(db, job, second, source))
        anchor = next(((i, s) for i, s in records if i["job"] == job and i["family"] == family), None)
        if not anchor:
            raise ValueError("请选择已完成的全市场日频持仓研究及其原撮合方式")
        try:
            left = read_series(db, lab, *anchor, phase, cutoff)
        except ValueError as error:
            return response | {"reason": str(error)}
        for info, study in records:
            if info["job"] == job or len(matches) + len(blocked) >= MAX_PARTNERS:
                continue
            try:
                right = read_series(db, lab, info, study, phase, cutoff)
                summary = mix.compare(left, right)
                matches.append({"partner": right.info, **summary})
            except ValueError as error:
                blocked.append({"partner": info, "reason": str(error)})
    # Order by common coverage, never by realized return or by the most favorable correlation.
    matches.sort(key=lambda m: (-m["days"], m["partner"]["job"], m["partner"]["family"]))
    response.update(anchor=left.info, blocked=blocked)
    if not matches:
        return response | {"reason": "该阶段暂无撮合来源相同且能逐日对账的其他策略"}
    selected = (
        next(
            (
                m
                for m in matches
                if m["partner"]["job"] == second and m["partner"]["family"] == query.partnerFamily
            ),
            None,
        )
        if second
        else matches[0]
    )
    if not selected:
        return response | {"reason": "所选策略在当前阶段缺少可核验的共同账本"}
    response["selected"] = selected["partner"]
    response["rows"] = selected["rows"]
    response["matches"] = [{k: v for k, v in match.items() if k != "rows"} for match in matches]
    return response
