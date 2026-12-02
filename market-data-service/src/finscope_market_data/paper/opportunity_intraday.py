"""Evaluate fresh issuer news in the active session and preserve every decision revision."""

from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
import sqlite3
import re

from .alpha_daily import ZONE, get, save
from .alpha_catalysts import issuer_event
from .alpha_trials import Panel
from .alpha_tape import RawTape
from .alpha_forward_prices import extend_panel, ForwardTape
from .opportunity_accounts import successor
from .opportunity_study import features, event_detail, FILE
from .opportunity_decisions import outside_pool, reviewed
from .event_impact import impact
from .opportunity_distribution import alternatives, context, estimate_opportunity
from ..research_fundamentals import FinancialHistory


def news_since(db, start, cut, names):
    matches = {}
    # Latest version of an item by the cutoff. All three availability clocks must have elapsed.
    for id_, title, pub, at in db.execute(
        """SELECT v.report_id,v.title,r.published_at,
            max(r.published_at,r.first_seen_at,v.detected_at) AS at FROM news_report_version v JOIN news_report r
            ON r.id=v.report_id WHERE v.detected_at>=? AND at>? AND at<=? ORDER BY at,v.version""",
        (start[:10], start, cut),
    ):
        headline = title.strip("【 ")
        code = None
        for i in range(min(16, len(headline)), 1, -1):
            code = names.get(headline[:i])
            if code:
                break
        if not code:
            continue
        rest = headline[i:].lstrip("：:， ")
        kind = issuer_event(rest)
        if not kind and re.search(
            r"未获批(?:上市|生产)|(?:中标|订单|获批|供货).{0,16}(?:不属实|被取消|已撤销)|"
            r"(?:澄清|否认).{0,12}(?:中标|签约|获批|获得订单)",
            rest,
        ):
            kind = "催化撤销"
        if not kind:
            for k, pattern in (
                ("财报披露", "发布.{0,8}(?:财报|季度报告|年报)|净利润同比"),
                ("产业政策", "获得.{0,12}补贴|纳入.{0,12}采购目录"),
                ("供需变化", "正式投产|宣布.{0,10}(?:停产|提价)|产能.{0,8}投产"),
            ):
                if re.search(pattern, rest):
                    kind = k
                    break
        if kind:
            matches[id_] = (
                code,
                dict(id=id_, title=title, published=pub, at=at, kind=kind),
            )
    return list(matches.values())


def scan(root, now, quotes=None):
    day = now.date().isoformat()
    path = root / "opportunity-sessions" / (day + ".json")
    archive = get(path, {})
    if "A07" not in archive:
        return
    frame = archive["A07"]
    end = frame["asOf"]
    cut = now.replace(tzinfo=None).isoformat()
    h = FinancialHistory(root, end, end)
    names = {v[0]: c for c, v in h.valuations.get(end, {}).items()}
    state = successor(root, "A07")
    book = (state or {}).get("book", dict(positions={}, cash=10000))
    for c, position in book["positions"].items():
        if position.get("name"):
            names.setdefault(position["name"], c)
    source = Path(get(root / "alpha-news-source.json")["path"])
    since = frame.get("newsThrough", end + "T15:00:00")
    with closing(
        sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        found = news_since(db, since, cut, names)
        if not found:
            return
        reactions = quotes(list(dict.fromkeys(c for c, _ in found))) if quotes else {}
        panel = Panel(root, end)
        extend_panel(root, panel, end)
        panel.days.append(day)
        panel.build(len(panel.days) - 1, h.industries(end), set(), None)
        groups = {r[0]: g for g in panel.groups[day] for r in g[3]}
        tape = ForwardTape(root, RawTape(root, end, end))
        by = {r["code"]: dict(r, events=list(r["events"])) for r in frame["rows"]}
        study = context(root, get(root / FILE))
        finance = get(root / "event-annual-reports.json", {})
        for code, n in found:
            if code not in groups:
                if code not in book["positions"]:
                    continue
                by.setdefault(code, outside_pool("A07", code, book["positions"][code]))
            if code not in by:
                f = features(panel, h, day, code, groups[code])
                by[code] = dict(
                    code=code,
                    name=h.valuations[end][code][0],
                    sector=groups[code][1],
                    price=tape.close(code, end),
                    score=0,
                    features=f,
                    estimate={},
                    roundTrip=None,
                    signal=n["title"],
                    events=[],
                    lot=200 if code.startswith(("688", "689")) else 100,
                )
            ev = event_detail(db, code, n, cut)
            bars = [
                b
                for b in reactions.get(code, [])
                if b.observed_at.astimezone(ZONE).date() == now.date()
                and b.observed_at.astimezone(ZONE) <= now
                and not getattr(b, "estimated_volume", False)
                and b.volume > 0
            ]
            reference = [
                b
                for b in bars
                if b.observed_at.astimezone(ZONE).replace(tzinfo=None).isoformat()
                <= n["at"]
            ]
            later = [
                b
                for b in bars
                if b.observed_at.astimezone(ZONE).replace(tzinfo=None).isoformat()
                > n["at"]
            ]
            base = reference[-1].close if reference else by[code]["price"]
            ev.update(
                sinceEvent=later[-1].close / base - 1 if later and base else None,
                pricedThrough=later[-1].observed_at.astimezone(ZONE).isoformat()
                if later
                else None,
                eventVolume=sum(
                    b.volume
                    for b in later
                    if (
                        b.observed_at.astimezone(ZONE).replace(tzinfo=None)
                        - timedelta(minutes=5)
                    ).isoformat()
                    >= n["at"]
                )
                if later
                else None,
            )
            ev["code"] = code
            ev["impact"] = impact(ev, finance.get(code, []), cut)
            by[code]["events"].append(ev)
            r = by[code]
            price = later[-1].close if later else r["price"]
            size = (
                int((10000 / 3 - 5) / (price * r["lot"])) * r["lot"] * price
                if price
                else 0
            )
            r["roundTrip"] = (
                0.0015 + 2 * max(5, 0.0003 * size) / size if size > 0 else None
            )
            r["estimate"] = estimate_opportunity(
                study, "A07", r["features"], r["events"], cut, r["roundTrip"]
            )
            by[code]["signal"] = n["title"]
            by[code]["score"] = len(by[code]["events"])
    state = successor(root, "A07")
    book = (state or {}).get("book", dict(positions={}, cash=10000))
    alternatives(list(by.values()), book["positions"])
    from copy import deepcopy

    frame.setdefault("revisions", []).append(
        {
            k: deepcopy(frame.get(k))
            for k in ("created", "decision", "modelError", "newsThrough", "rows")
        }
    )
    frame.update(rows=list(by.values()), newsThrough=cut)
    frame.update(
        decision=None,
        created=datetime.now(ZONE).isoformat(),
        modelError="事件已更新，等待估值判断",
    )
    save(path, archive)
    try:
        frame["decision"] = reviewed(
            "A07", frame["rows"], book["positions"], book["cash"], cut
        )
        frame.pop("modelError", None)
    except (RuntimeError, ValueError, TimeoutError, OSError) as exc:
        frame.update(
            modelError=type(exc).__name__ + " · 新事件未获合规判断", decision=None
        )
    frame["created"] = datetime.now(ZONE).isoformat()
    save(path, archive)
