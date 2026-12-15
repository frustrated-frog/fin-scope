"""Issuer-specific order headlines observable by the decision close, with version and cancellation evidence."""
from collections import defaultdict
from copy import deepcopy
from datetime import date
from pathlib import Path
import re

from ..forecast.trading_calendar import consecutive_observed_sessions
from .alpha_daily import get
from .releases.events_v1 import NewsArchive, issuer_event

EXCLUDED = re.compile(
    "进展|候选|预中标|框架|意向|中标公示|招标公告|尚待|尚需|有望|补充公告|更正公告|补充协议|变更公告|"
    "(?:拟|计划|预计|将于|有意)[^，。；]*(?:签订|签署|中标)|"
    "(?:近期|累计|合计|自.{1,12}日起|至.{1,3}月).{0,22}(?:中标|签署|签订)|中标多[个项]"
)
BLOCK = ("重大不利", "催化撤销")


def load(root, sessions, start, end):
    index = sessions.index(start)
    path = Path(get(root / "alpha-news-source.json", {}).get("path", ""))
    if index < 5 or not path.is_file():
        raise ValueError("缺少前五个交易日或已绑定的新闻版本库")
    return NewsArchive(path, sessions[index - 5], end)


def subject(title, names):
    headline = (title or "").strip("【 ")
    for length in range(min(16, len(headline)), 1, -1):
        issuer = headline[:length]
        if issuer in names:
            rest = headline[length:].lstrip("：:， ")
            if not rest or rest.startswith(("与", "和", "、")):
                return None, None
            kind = issuer_event(rest)
            if kind == "合同订单" and EXCLUDED.search(rest):
                return None, None
            return names[issuer], kind
    return None, None


def evidence(archive, sessions, day, members):
    i = sessions.index(day)
    days = sessions[i - 5:i + 1]
    if len(days) != 6 or not all(consecutive_observed_sessions(date.fromisoformat(a), date.fromisoformat(b))
                                 for a, b in zip(days, days[1:])):
        raise ValueError("缺少连续新闻观察期")
    start, previous, cutoff = (d + "T15:00:00" for d in (days[0], days[-2], day))
    names = {}
    for member in members.values():
        name, code = member["name"], member["code"]
        names[name] = code if name not in names else None
    latest, earlier, feeds = {}, set(), set()
    for report, version, title, provider, published, available in archive.rows:
        if available > cutoff:
            break
        if available <= start:
            continue
        if available > previous:
            feeds.add(provider)
        else:
            earlier.add(report)
        if published > start:
            latest[report] = (version, title, provider, published, available)
    if not feeds:
        raise ValueError("相邻收盘之间没有可核验的新闻版本")
    old, blocked, fresh = set(), {}, defaultdict(list)
    for report, (version, title, provider, published, available) in latest.items():
        code, kind = subject(title, names)
        if not code or not kind:
            continue
        record = dict(code=code, kind=kind, id=report, version=version, source=provider,
                      title=title[:180], published=published, at=available)
        if kind in BLOCK:
            blocked[code] = record
        elif kind == "合同订单":
            if report in earlier or published <= previous:
                old.add(code)
            elif version == 1:
                fresh[code].append(record)
    events = []
    for code, items in sorted(fresh.items()):
        first = min(items, key=lambda item: (item["at"], item["id"]))
        reason = "近期有撤销或不利消息" if code in blocked else "五日内已有同公司订单" if code in old else None
        events.append(dict(first, reports=len(items), reason=reason))
    return dict(since=previous, cutoff=cutoff, feeds=sorted(feeds), events=events, blocked=list(blocked.values()))


def attach(frame, evidence):
    """Leave the broad daily screen in the audit, send only affected issuers into the sandbox."""
    inputs = {}
    for event in evidence["events"]:
        code = event["code"]
        if code not in frame:
            event["reason"] = event["reason"] or "未通过当日行情与流动性初筛"
        elif not event["reason"]:
            inputs[code] = dict(frame[code], order_event="NEW")
    for risk in evidence["blocked"]:
        code = risk["code"]
        inputs[code] = dict(frame.get(code, {}), order_event="BLOCKED")
    return inputs


def archived_evidence(frozen, sessions, day):
    """Replay the original close's news snapshot, checking the cutoffs before attaching market data."""
    audit = deepcopy(frozen.get(day))
    i = sessions.index(day)
    if (not audit or not i or audit.get("since") != sessions[i - 1] + "T15:00:00"
            or audit.get("cutoff") != day + "T15:00:00" or not audit.get("feeds")):
        raise ValueError(f"{day} 缺少原研究的收盘新闻快照")
    for item in audit["events"] + audit["blocked"]:
        if not item.get("at") or item["at"] > audit["cutoff"] or item["published"] > audit["cutoff"]:
            raise ValueError(f"{day} 原研究新闻时点无效")
    for event in audit["events"]:
        if event["reason"] == "未通过当日行情与流动性初筛":
            event["reason"] = None  # Recheck the original day's liquidity screen in attach().
    return audit


def schedule(panel, selection, *, frozen=None):
    sessions = sorted(panel.index)
    archive = load(selection.root, sessions, panel.days[0], panel.days[-1]) if frozen is None else None
    frames = {}
    for day in panel.days:
        frame = selection.apply(panel.rows(day), day)
        if not frame:
            raise ValueError(f"{day} 缺少有效流动性截面")
        audit = (evidence(archive, sessions, day, panel.members[day]) if frozen is None
                 else archived_evidence(frozen, sessions, day))
        inputs = attach(frame, audit)
        ranked = [c for c in frame if c in inputs] + sorted(inputs.keys() - frame.keys())
        selection.sessions[day].update(liquid=len(frame), contracts=audit, candidates=ranked, ready=ranked)
        frames[day] = inputs
    return frames
