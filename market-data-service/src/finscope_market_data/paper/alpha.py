"""Calibrate ranked signals on immutable, dated research cohorts, independently of fills."""
from collections import defaultdict
from datetime import timedelta
from functools import lru_cache
import json
from statistics import fmean

from ..forecast.trading_calendar import next_session, previous_session
from .classic_components import percentiles, selection
from .classic_universe import as_of
from .engine import INTERVAL

HORIZON = 3
MIN_DAYS = 8
CLOCKS = ("09:35", "10:15", "14:45")
WINDOWS = ((1, 0), (3, 0), (3, 1), (5, 0), (5, 1), (5, 3))


def session_at(at, sessions):
    for _ in range(sessions):
        day = next_session(at.date())
        if day is None:
            return None
        at += timedelta(days=(day - at.date()).days)
    return at


def groups(scores):
    return {code: min(2, int((rank - .5 / len(scores)) * 3)) for code, rank in percentiles(scores).items()}


def research(panel, timeline, recipe):
    # The next bar's open is a common price reference, not a simulated fill.
    quotes = defaultdict(dict)
    unsafe = defaultdict(set)
    formation = defaultdict(dict)
    through = None
    for code, bars in panel.items():
        for bar in bars:
            at = bar.observed_at
            through = max(at, through or at)
            if not bar.actionsVerified or bar.actions:
                unsafe[code].add(at.date())
            if at.strftime("%H:%M") in CLOCKS:
                formation[at][code] = [dict(close=bar.close, volume=None if getattr(bar, "estimated_volume", False) else bar.volume,
                                             high=bar.high, low=bar.low, dailyWindow=bar.dailyWindow)]
            elif (at - INTERVAL).strftime("%H:%M") in CLOCKS and bar.volume and bar.high > bar.low:
                if not getattr(bar, "estimated_volume", False):
                    quotes[at - INTERVAL][code] = bar.open
    samples = defaultdict(list)
    for at, rows in sorted(formation.items()):
        base = as_of(timeline, at)
        if not base:
            continue
        _, _, scores = selection(rows, recipe, base["codes"])
        if len(scores) < 3:
            continue
        buckets = groups(scores)
        for horizon in (1, 3, 5):
            delays = [d for h, d in WINDOWS if h == horizon]
            end = session_at(at, horizon)
            starts = [session_at(at, delay) for delay in delays]
            if not end or not all(starts):
                continue
            # Freeze ranks first; use the same verifiable names for every entry delay.
            verified = [c for c in scores if at.date() not in unsafe[c]]
            matched = [c for c in verified if all(c in quotes.get(t, {}) for t in [*starts, end])
                       and not any(at.date() <= day <= end.date() for day in unsafe[c])]
            if len(matched) < max(3, .8 * len(verified)):
                continue
            for delay, start in zip(delays, starts):
                returns = {c: quotes[end][c] / quotes[start][c] - 1 for c in matched}
                benchmark = fmean(returns.values())
                for group in set(buckets.values()):
                    values = [v for c, v in returns.items() if buckets[c] == group]
                    if not values:
                        continue
                    gross = fmean(values)
                    samples[at.strftime("%H:%M"), group, horizon, delay].append(
                        (gross, gross - benchmark, len(values), sum(g == group for g in buckets.values()), at, end))
    rows = []
    for (clock, group, horizon, delay), sample in sorted(samples.items()):
        days = len(sample)
        blocks = []
        for obs in sample:
            if not blocks or obs[4] >= blocks[-1][5]:
                blocks.append(obs)
        rows.append(dict(blocks=len(blocks), positiveBlocks=sum(obs[1] > 0 for obs in blocks), clock=clock, group=group, horizon=horizon, delay=delay, days=days,
                         observations=sum(s[2] for s in sample), eligible=sum(s[3] for s in sample), gross=fmean(s[0] for s in sample),
                         excess=fmean(s[1] for s in sample), positiveDays=sum(s[1] > 0 for s in sample)))
    return dict(protocol="daily-rank-cohort-v2", through=through.isoformat() if through else None,
                minDays=MIN_DAYS, horizon=HORIZON, rows=rows)


class FrozenAlpha:
    def __init__(self, lab):
        self.lab = lab
        self.cached = lru_cache(maxsize=16)(self.load)

    def for_version(self, version):
        with self.lab.db() as db:
            source = db.execute("""SELECT fingerprint, json_extract(spec,'$.rule.recipe'),
                json_extract(history,'$.classicSnapshots'), json_extract(history,'$.universeTimeline')
                FROM paper_version WHERE id=COALESCE(
                    (SELECT json_extract(spec,'$.rule.studySource') FROM paper_version WHERE id=?), ?
                )""", (version, version)).fetchone()
        if not source or not all(source):
            return {}
        try:
            return self.cached(*source)
        except (OSError, ValueError):
            return {}

    def load(self, fingerprint, recipe, digests, timeline):
        panel = {}
        for digest in json.loads(digests):
            panel.update(self.lab.jobs.read_panel(digest, daily_window=True))
        return research(panel, json.loads(timeline), json.loads(recipe))


def signals(study, scores, candidates, at, family):
    eligible = {c: scores[c] for c in candidates if c in scores}
    expiry = session_at(at, HORIZON)
    through = study.get("through")
    rows = study.get("rows", []) if through and through < at.isoformat() else []
    estimates = {r["group"]: r for r in rows if r["clock"] == at.strftime("%H:%M")
                 and r["horizon"] == HORIZON and not r["delay"]}
    result = {}
    for code, group in groups(eligible).items():
        row = estimates.get(group, {})
        days = row.get("days", 0)
        usable = days >= MIN_DAYS and expiry is not None
        delayed = next((r for r in rows if r["group"] == group and r["clock"] == at.strftime("%H:%M")
                        and r["horizon"] == HORIZON and r["delay"] == 1 and r["days"] >= MIN_DAYS), {})
        result[code] = dict(confidence="DESCRIPTIVE" if usable else "INSUFFICIENT",
                            blocks=row.get("blocks", 0), positiveBlocks=row.get("positiveBlocks", 0),
                            delayedExcess=delayed.get("excess"), id=f"{family}/{code}/{at.isoformat()}", at=at.isoformat(),
                            score=scores[code], group=group, direction="LONG" if scores[code] > 0 else "NEUTRAL",
                            horizon=HORIZON, expires=expiry.isoformat() if expiry else None,
                            expectedReturn=row["gross"] if usable else None, expectedExcess=row["excess"] if usable else None,
                            sampleDays=days, observations=row.get("observations", 0), eligible=row.get("eligible", 0),
                            positiveDays=row.get("positiveDays", 0), calibratedThrough=through if rows else None)
    return result


def issue_daily(book, histories, entry, recipe, at, load_study):
    """Use the first observed calibrated clock with fresh daily inputs. Freeze its entire cohort."""
    if not entry or at.strftime("%H:%M") not in CLOCKS:
        return None
    feature_day = str(previous_session(at.date()))
    if (book.get("dailyAlpha") or {}).get("featureDay", "") >= feature_day:
        return None
    rows = {}
    for code in entry["codes"]:
        bars = histories.get(code)
        if not bars:
            continue
        bar = bars[-1]
        daily = getattr(bar, "dailyWindow", ())
        if bar.observed_at != at or not daily or daily[-1]["at"][:10] != feature_day:
            continue
        rows[code] = [dict(dailyWindow=daily, close=bar.close, high=bar.high, low=bar.low,
                           volume=None if getattr(bar, "estimated_volume", False) else bar.volume)]
    candidates, data, scores = selection(rows, recipe.model_dump(), entry["codes"])
    if not scores or len(scores) < min(3, len(entry["codes"])):
        return None
    issued = signals(load_study(), scores, candidates, at, recipe.family)
    for code, signal in issued.items():
        signal.update(featureDay=feature_day, issuedAt=at.isoformat(), formationPrice=rows[code][0]["close"],
                      annualVol=data[code]["volatility"] * 252**.5)
    book["dailyAlphaReferences"] = {}
    book["dailyAlpha"] = dict(featureDay=feature_day, at=at.isoformat(), universeAt=entry["at"], signals=issued)
    return book["dailyAlpha"]


def active_signals(book, at):
    return {c: s for c, s in book.get("dailyAlpha", {}).get("signals", {}).items()
            if s["expires"] and s["at"] <= at.isoformat() < s["expires"]
            and book.get("actionWindows", {}).get(c, {}).get("exDate", "") < s["at"][:10]}
