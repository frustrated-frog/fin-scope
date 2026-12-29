"""Calendar and hypotheses fixed by 7eca0f1f. No changes to the live or forward calendars."""
from datetime import date, timedelta
from functools import lru_cache

from . import archive

VERSION = "early-cn-v1"
FIRST = date(2017, 10, 9)
LAST = date(2021, 12, 31)
VALUE = "2018-01-31"
QUALITY = "2019-03-29"
VALUE_RULES = ("EP_ONLY", "L4")
QUALITY_RULES = (*VALUE_RULES, "REPORT", "LOCK", "CASH_VETO")
RULES = {"value": VALUE_RULES, "quality": QUALITY_RULES}
STARTS = {"value": VALUE, "quality": QUALITY}
TESTS = {
    "value": (("EP_ONLY", "510880"), ("L4", "510880"), ("EP_ONLY", "L4")),
    "quality": (("CASH_VETO", "EP_ONLY"), ("CASH_VETO", "512890"), ("EP_ONLY", "512890"),
                ("REPORT", "EP_ONLY"), ("LOCK", "REPORT"), ("LOCK", "EP_ONLY")),
}
# SSE 2018 .. 2021 annual notices, including 2018-12-31 and the May 2019 / January 2020 amendments.
CLOSURES = {
    2017: (),
    2018: ((101, 101), (215, 221), (405, 407), (429, 501), (616, 618), (922, 924), (1001, 1007), (1231, 1231)),
    2019: ((101, 101), (204, 210), (405, 407), (501, 504), (607, 609), (913, 915), (1001, 1007)),
    2020: ((101, 101), (124, 202), (404, 406), (501, 505), (625, 627), (1001, 1008)),
    2021: ((101, 103), (211, 217), (403, 405), (501, 505), (612, 614), (919, 921), (1001, 1007)),
}


def folder(root):
    return root / archive.FOLDER / VERSION


@lru_cache(maxsize=1)
def _sessions(day, last, holidays):
    closed = dict(holidays)
    dates = []
    while day <= last:
        code = 100 * day.month + day.day
        if day.weekday() < 5 and not any(a <= code <= b for a, b in closed[day.year]):
            dates.append(str(day))
        day += timedelta(days=1)
    return tuple(dates)


def sessions():
    return list(_sessions(FIRST, LAST, tuple(CLOSURES.items())))


def months():
    days = sessions()
    return [day for day, after in zip(days, days[1:]) if day >= VALUE and day[:7] != after[:7]]


def snapshots():
    ends = months()
    i = ends.index(QUALITY)
    if i != 14 or len(ends) != 47:
        raise ValueError("早期研究信号与估算起点不符")
    return {ends[j]: tuple(ends[j-n] for n in (1, 13, 2, 14)) for j in range(i, len(ends))}
