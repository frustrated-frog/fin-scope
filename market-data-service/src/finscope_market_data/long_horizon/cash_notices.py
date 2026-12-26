"""Supplementary public cash notices. They never mutate the as-imported event archive."""
from dataclasses import dataclass, replace
from math import isclose


@dataclass(frozen=True)
class Notice:
    code: str
    name: str
    notice: str
    record: str
    ex: str
    original: float | None
    cash: float
    reference: float
    url: str


# Total cash per entitled share and the exchange reference adjustment can differ after buybacks.
NOTICES = (
    Notice("601028", "玉龙股份", "2022-11-07", "2022-11-10", "2022-11-11", None, 0.064, 0.064,
           "https://epaper.cs.com.cn/zgzqb/html/2022-11/07/nw.D110000zgzqb_20221107_4-A15.htm"),
    Notice("600837", "海通证券", "2023-07-21", "2023-07-27", "2023-07-28", None, 0.21, 0.21,
           "https://stockn.xueqiu.com/06837/20230720537267.pdf"),
    Notice("600007", "中国国贸", "2024-06-18", "2024-06-21", "2024-06-24", 0.8, 1.3, 1.3,
           "https://static.cninfo.com.cn/finalpage/2024-06-18/1220377252.PDF"),
    Notice("002352", "顺丰控股", "2024-10-31", "2024-11-06", "2024-11-07", 0.4, 1.4, 1.393962,
           "https://pdf.dfcfw.com/pdf/H2_AN202410301640607006_1.pdf"),
    Notice("002001", "新和成", "2025-01-15", "2025-01-21", "2025-01-22", None, 0.2, 0.2,
           "https://disc.static.szse.cn/disc/disk03/finalpage/2025-01-15/cb04d989-134c-41a2-9972-37be1fdc4a85.PDF"),
    Notice("600803", "新奥股份", "2025-07-16", "2025-07-21", "2025-07-22", 0.81, 1.03, 1.03,
           "https://static.cninfo.com.cn/finalpage/2025-07-16/1224176257.PDF"),
    Notice("000538", "云南白药", "2026-09-17", "2026-09-23", "2026-09-24", None, 1.038, 1.038,
           "https://static.cninfo.com.cn/finalpage/2026-09-17/1225567703.PDF"),
)


def corrected(tape, notices=NOTICES):
    """Reject a different upstream version, wrong ex date, or a notice inconsistent with raw quotes."""
    actions = tape.actions.copy()
    reviewed = []
    applied = set()
    for item in notices:
        if item.ex > tape.days[-1]:
            continue
        key = (item.ex, item.code)
        i = tape.days.index(item.ex)
        if (key in applied or not i or item.notice > item.record or tape.days[i - 1] != item.record
                or not item.url.startswith("https://") or item.cash <= 0 or item.reference <= 0):
            raise ValueError(f"{key} 公告日期、金额、出处或唯一性不符")
        applied.add(key)
        prior = actions.get(key, [])
        if item.original is None:
            if prior:
                raise ValueError(f"{key} 原始档案已有该分红，不可叠加")
        elif (len(prior) != 1 or prior[0]["shares"] or prior[0]["record"] != item.record
              or not isclose(prior[0]["cash"], item.original, abs_tol=1e-8)):
            raise ValueError(f"{key} 待替换分配与原版本不一致")
        j = tape.codes.index(item.code)
        close = float(tape.bars[i - 1, j]["close"])
        reference = float(tape.bars[i, j]["previous"])
        if (min(close, reference) <= 0 or abs(close - reference - item.reference) > .005001
                or not 0 < item.reference <= item.cash):
            raise ValueError(f"{key} 除息参考调整与公告不一致")
        actions[key] = [dict(code=item.code, notice=item.notice, record=item.record, ex=item.ex,
                             cash=item.cash, shares=0., verified=True)]
        reviewed.append(vars(item).copy())
    return replace(tape, actions=actions, sources={**tape.sources, "cashNotices": reviewed})
