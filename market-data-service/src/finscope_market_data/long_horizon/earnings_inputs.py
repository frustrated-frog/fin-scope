"""Align ratios to the exact historical month-ends. Do not read a current market snapshot."""
from dataclasses import dataclass
from datetime import date

from . import early_protocol, early_sources, earnings_industries as sectors, quality_inputs


def months_between(later, earlier):
    a, b = date.fromisoformat(later), date.fromisoformat(earlier)
    return 12 * (a.year - b.year) + a.month - b.month


def dates(current):
    stamps = early_protocol.months() + [s["day"] for s in current["parts"]["latest"]["signals"]]
    if (len(stamps) != 107 or stamps[-1] != "2026-11-30"
            or any(months_between(b, a) != 1 for a, b in zip(stamps, stamps[1:]))):
        raise ValueError("盈利研究月末日期不连续")
    return stamps


def required(stamps, day, lag):
    if lag not in (0, 1):
        raise ValueError("盈利信号只允许登记的两个时点")
    end = stamps.index(day) - lag
    if end < 7:
        raise ValueError("盈利信号预热不满七个月")
    grid = tuple(stamps[end-n] for n in (1, 4, 7))
    if [months_between(day, d) for d in grid] != [lag+1, lag+4, lag+7]:
        raise ValueError("盈利信号估值月份错位")
    return grid, sectors.as_of(stamps[end])


def expired(day, vintage):
    months = months_between(day, vintage)
    return months > 18 or (months == 18 and day[-2:] > vintage[-2:])


@dataclass(frozen=True)
class Inputs:
    dates: list
    ratios: dict
    industries: dict

    def through(self, stamp):
        return Inputs([d for d in self.dates if d <= stamp],
                      {k: v for k, v in self.ratios.items() if k < stamp},
                      {k: v for k, v in self.industries.items() if k < stamp})


def load(root, current):
    groups, notices = sectors.load(root)
    stamps = dates(current)
    ratios, manifest = {}, []
    for stamp in stamps[:-1]:
        if stamp < "2021-12":
            item = early_sources.read(root, "valuation", stamp)
        else:
            item = quality_inputs.read(root, "ratios", stamp)
        if len(item["result"]) < 3000:
            raise ValueError(f"{stamp} 估值截面不足三千只")
        ratios[stamp] = item["result"]
        manifest.append(dict(day=stamp, count=len(item["result"]), digest=item["digest"]))
    return Inputs(stamps, ratios, groups), dict(ratios=manifest, industries=notices)
