"""Parameters registered in docs/quant/2026-12-26-长周期选股研究协议.md."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

from ..research_calendar import FIRST, sessions

PREVIOUS = "cn-long-v1"
VERSION = "cn-long-v2"
# The accounting correction must never redraw the matched peer portfolios.
PEER_SEED = "cn-long-v1"
FIRST_SIGNAL = "2021-12-31"
END = date(2026, 12, 25)
CAPITAL = 250_000
CANDIDATES = ("L1", "L2", "L3", "L4")
MATCHES = 20


def dates(through=END):
    local = datetime.now(ZoneInfo("Asia/Shanghai"))
    if through > local.date() or (through == local.date() and local.hour < 15) or str(through) <= FIRST_SIGNAL:
        raise ValueError("回放截止日无效")
    days = list(sessions(FIRST, through))
    if days[-1] != str(through):
        raise ValueError("请指定已收盘的交易日")
    return days


def signals(days):
    return [day for day, after in zip(days, days[1:]) if day >= FIRST_SIGNAL and day[:7] != after[:7]]
