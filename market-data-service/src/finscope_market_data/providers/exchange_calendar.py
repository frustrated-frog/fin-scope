"""Read the annual Shanghai exchange schedule and compare the complete A-share session list."""

import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .http import ProviderHttpClient

SSE_URL = "https://www.sse.com.cn/disclosure/dealinstruc/closed/"
SHANGHAI = ZoneInfo("Asia/Shanghai")
HOLIDAYS = {"元旦", "春节", "清明节", "劳动节", "端午节", "中秋节", "国庆节"}
DAY = r"(\d{1,2})月(\d{1,2})日（星期([一二三四五六日天])）"
PERIOD = re.compile(DAY + "(?:至" + DAY + ")?休市，" + DAY + r"起照常开市。")


def schedule_rows(page, year):
    heading = re.search(rf"<strong>\s*{year}年休市安排\s*</strong>", page)
    if not heading:
        return None
    table = re.match(
        r"(?:\s|<br\s*/?>|<div\b[^>]*>)*<table\b[^>]*>(.*?)</table>", page[heading.end() :], re.DOTALL
    )
    if not table:
        raise ValueError("缺少交易所年度休市表")
    rows = []
    for line in re.findall(r"<tr\b[^>]*>(.*?)</tr>", table[1], re.DOTALL):
        cells = [
            re.sub(r"\s+", "", re.sub(r"<[^>]*>", "", cell))
            for cell in re.findall(r"<td\b[^>]*>(.*?)</td>", line, re.DOTALL)
        ]
        if len(cells) != 2:
            raise ValueError("交易所休市表格式变化")
        rows.append(cells)
    return rows


def _date(year, month, day, weekday):
    result = date(year, int(month), int(day))
    if "一二三四五六日"[result.weekday()] != weekday.replace("天", "日"):
        raise ValueError("交易所休市表星期不一致")
    return result


def closures(year, rows):
    seen, intervals = set(), []
    for name, text in rows:
        holidays = name.rstrip("：").split("、")
        if any(h not in HOLIDAYS or h in seen for h in holidays):
            raise ValueError("交易所节假日名称重复或未知")
        seen.update(holidays)
        match = PERIOD.match(text)
        if not match:
            raise ValueError("休市和恢复交易日期不完整")
        first = _date(year, *match.groups()[:3])
        last = _date(year, *match.groups()[3:6]) if match[4] else first
        reopen = _date(year, *match.groups()[6:])
        if last < first or (intervals and first <= intervals[-1][1]):
            raise ValueError("休市区间无效")
        following = last + timedelta(days=1)
        while following.weekday() >= 5:
            following += timedelta(days=1)
        if following != reopen:
            raise ValueError("恢复交易日期不一致")
        intervals.append((first, last))
    if seen != HOLIDAYS:
        raise ValueError("交易所全年休市安排尚不完整")
    return intervals


def trading_days(payload, year):
    days = []
    for item in payload["item"]:
        stamp = item["date_ms"]
        if type(stamp) is not int:
            raise ValueError("交易日时间戳无效")
        local = datetime.fromtimestamp(stamp / 1000, SHANGHAI)
        day = local.date()
        if (
            day.year != year
            or local.time() != datetime.min.time()
            or item["date"] != day.strftime("%Y%m%d")
            or day.weekday() >= 5
            or (days and days[-1] >= str(day))
        ):
            raise ValueError("交易日序列、日期或时区不一致")
        days.append(str(day))
    return days


def verify(year, evidence):
    if evidence["source"] != SSE_URL or evidence["year"] != year:
        raise ValueError("休市表来源或年份不一致")
    intervals = closures(year, evidence["schedule"])
    day, expected = date(year, 1, 1), []
    while day.year == year:
        if day.weekday() < 5 and not any(start <= day <= end for start, end in intervals):
            expected.append(str(day))
        day += timedelta(days=1)
    if expected != evidence["sessions"]:
        raise ValueError("沪深交易日序列与交易所年度休市表不一致")
    return [(start.strftime("%m-%d"), end.strftime("%m-%d")) for start, end in intervals]


async def fetch(year, api):
    http = ProviderHttpClient()
    try:
        page = await http.get_text("SSE", SSE_URL, encoding="utf-8")
    finally:
        await http.aclose()
    rows = schedule_rows(page, year)
    if rows is None:
        return None
    payload = await api.get_data(
        "/api/a-share/calendar/trading-days",
        {
            "start_date": f"{year}0101",
            "end_date": f"{year}1231",
        },
    )
    return {
        "source": SSE_URL,
        "year": year,
        "schedule": rows,
        "sessions": trading_days(payload, year),
        "checkedAt": datetime.now(SHANGHAI).isoformat(),
    }
