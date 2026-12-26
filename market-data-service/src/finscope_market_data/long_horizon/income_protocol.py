"""Registered in 0f0f9fa8. All three eras are independent, long-only historical research."""
from . import archive, early_protocol, protocol, statistics

VERSION = "income-strength-v1"
FIRST = "2010-01-04"
LAST = "2017-12-29"
PRIMARY = "BALANCED"
RULES = (PRIMARY, "INCOME", "STRENGTH", "RAW", "QUIET")
SPANS = {
    "past": ("2013-01-31", early_protocol.QUALITY, "510880", 74),
    "middle": (early_protocol.QUALITY, protocol.FIRST_SIGNAL, "512890", 33),
    "latest": (protocol.FIRST_SIGNAL, str(protocol.END), "512890", 59),
}
COUNT = 3400
ANNUAL = (242, 244, 243, 238, 245, 244, 244, 244)


def folder(root):
    return root / archive.FOLDER / VERSION


def pairs(name):
    return tuple((PRIMARY, peer) for peer in (SPANS[name][2], "510300", *RULES[1:]))


def endpoints(name, dates):
    first, last, _, n = SPANS[name]
    if dates[0] != first or dates[-1] != last:
        raise ValueError("现金分红研究区间不符")
    # 2019-03-29 was the last trading day before a weekend. The later calendar starts in 2021.
    points = ([0] + [i for i in range(1, len(dates) - 1) if dates[i][:7] != dates[i+1][:7]] + [len(dates)-1]
              if name == "past" else statistics.month_points(dates[1:]))
    if len(points) != n + 1:
        raise ValueError("现金分红完整月份不足或末月越界")
    return points


def windows(name, dates):
    points = endpoints(name, dates)
    return [("full", 0, len(dates) - 1), *(("year", a, b) for a, b in zip(points, points[12:]))]
