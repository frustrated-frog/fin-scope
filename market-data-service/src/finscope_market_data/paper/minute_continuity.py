"""Measure suspensions between live polls and bound gaps by the recorded session clock."""

import sys
import time
from collections import defaultdict
from datetime import datetime

from ..overnight.engine import expected_times
from . import minute_poll
from .engine import INTERVAL, SHANGHAI

SCHEMA = """
CREATE TABLE IF NOT EXISTS paper_minute_elapsed (
    started TEXT PRIMARY KEY REFERENCES paper_minute_poll(started),
    previous TEXT NOT NULL, suspended_ms INTEGER NOT NULL CHECK(suspended_ms >= 0));
"""
CLOSES = expected_times("15:00")


def _sample():
    # The two Darwin clocks advance at the same rate while awake. Only the first
    # includes sleep. Keep absolute readings in memory, never read system logs.
    if sys.platform != "darwin" or not hasattr(time, "CLOCK_UPTIME_RAW") or not hasattr(time, "CLOCK_MONOTONIC_RAW"):
        return None
    try:
        return time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW), time.clock_gettime_ns(time.CLOCK_UPTIME_RAW)
    except (OSError, ValueError):
        return None


def _session(stamp):
    return stamp.date(), stamp.hour < 12


class PollClock:
    def __init__(self):
        self.previous = None

    def measure(self, now):
        prior = self.previous
        current = _sample()
        self.previous = (now, *current) if current else None
        return self._delta(prior, current, now)

    def at_check(self, now):
        """Observe the interval to a checkpoint without moving the last actual poll."""
        prior = self.previous
        return self._delta(prior, _sample(), now) if prior else None

    @staticmethod
    def _delta(prior, current, now):
        if not current or not prior or _session(prior[0]) != _session(now):
            return None
        elapsed = (current[0] - prior[1]) / 1e9
        awake = (current[1] - prior[2]) / 1e9
        wall = (now - prior[0]).total_seconds()
        if wall <= 0 or elapsed < 0 or awake < 0 or abs(elapsed - wall) > 1 or awake > elapsed + .001:
            return None
        return now.isoformat(), prior[0].isoformat(), max(0, round((elapsed - awake) * 1000))


def read(db, first, last, *, before=None):
    """Load only common polling evidence. Old read-only archives may predate either table."""
    tables = {row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('paper_minute_poll','paper_minute_elapsed')"
    )}
    batches = defaultdict(list)
    if "paper_minute_poll" not in tables:
        return batches
    bounds = (first, min(last + "Z", before) if before else last + "Z")
    elapsed = {}
    if "paper_minute_elapsed" in tables:
        for start, previous, ms in db.execute(
            "SELECT started,previous,suspended_ms FROM paper_minute_elapsed WHERE started>=? AND started<?", bounds
        ):
            elapsed[start] = (previous, ms)
    for start, in db.execute(
        "SELECT started FROM paper_minute_poll WHERE started>=? AND started<? ORDER BY started", bounds
    ):
        stamp = datetime.fromisoformat(start)
        batches[_session(stamp)].append((stamp, elapsed.get(start)))
    return batches


def trace(batches, end):
    """Poll starts must allow for the close delay and the account's five-minute freshness limit."""
    session = batches.get(_session(end), ())
    first = end + minute_poll.CLOSE_DELAY
    last = end + INTERVAL
    result = {"at": end.isoformat(), "polls": 0}
    before = None
    for start, measure in session:
        if start < first:
            before = start
        elif start <= last:
            result.setdefault("firstPoll", start.isoformat())
            result["polls"] += 1
        else:
            if not result["polls"]:
                result["next"] = start.isoformat()
                if before is not None and measure and before.isoformat() == measure[0]:
                    result["suspendedMs"] = measure[1]
            break
    if not result["polls"] and before:
        result["previous"] = before.isoformat()
    return result


def matching_closes(available):
    """Both boundaries count for an exactly aligned signal. Never span a session break."""
    start = available.astimezone(SHANGHAI)
    for clock in CLOSES:
        end = start.replace(hour=int(clock[:2]), minute=int(clock[3:]), second=0, microsecond=0)
        if INTERVAL <= end - start <= 2 * INTERVAL:
            yield end


def expired_windows(batches, available):
    return [trace(batches, end) for end in matching_closes(datetime.fromisoformat(available))]
