"""Dated Eastmoney implementation notices, independent from the trading account ledger."""
from datetime import date
from math import isclose, isfinite
import re

from .base import ProviderError
from .research_history import URL

_COLUMNS = ("SECUCODE,REPORT_DATE,EQUITY_RECORD_DATE,EX_DIVIDEND_DATE,ASSIGN_PROGRESS,"
            "BONUS_IT_RATIO,BONUS_RATIO,IT_RATIO,PRETAX_BONUS_RMB,NOTICE_DATE")


def _terms(item, start, end):
    ex = date.fromisoformat(item["EX_DIVIDEND_DATE"][:10])
    symbol = item["SECUCODE"]
    if not start <= ex <= end or not re.fullmatch(r"[0-9]{6}\.[A-Z]{2}", symbol):
        raise ValueError("分配记录证券或日期错配")
    if not re.fullmatch(r"(6[0-9]{5}\.SH|[03][0-9]{5}\.SZ)", symbol):
        return None
    record = str(item["EQUITY_RECORD_DATE"] or "")[:10]
    notice = str(item["NOTICE_DATE"] or "")[:10]
    values = [float(item[k]) if item[k] is not None else 0. for k in
              ("PRETAX_BONUS_RMB", "BONUS_IT_RATIO", "BONUS_RATIO", "IT_RATIO")]
    if any(not isfinite(x) or x < 0 for x in values):
        raise ValueError("每十股分配数值异常")
    cash, shares, bonus, converted = values
    # Non-standard or post-dated terms remain visible but cannot credit the cash book.
    verified = bool(item["ASSIGN_PROGRESS"] == "实施分配" and notice and record
                    and date.fromisoformat(notice) <= date.fromisoformat(record) < ex
                    and isclose(shares, bonus + converted, abs_tol=1e-8) and (cash or shares))
    return dict(code=symbol[:6], ex=str(ex), notice=notice, record=record, verified=verified,
                cash=cash / 10, shares=shares / 10, period=item["REPORT_DATE"][:10])


async def distributions(http, start, end):
    if start > end or (end - start).days > 366:
        raise ValueError("单次分配核验跨度超过一年或日期倒置")
    params = dict(reportName="RPT_SHAREBONUS_DET", columns=_COLUMNS, pageSize=500,
                  sortColumns="EX_DIVIDEND_DATE,SECUCODE,REPORT_DATE", sortTypes="1,1,1",
                  source="WEB", client="WEB",
                  filter=f"(EX_DIVIDEND_DATE>='{start}')(EX_DIVIDEND_DATE<='{end}')")
    rows, seen = [], set()
    expected, page, pages = None, 1, 1
    while page <= pages:
        response = await http.get_json("EASTMONEY_RESEARCH", URL, params=dict(params, pageNumber=page))
        result = response.get("result")
        if not response.get("success") or not result:
            raise ProviderError("DISTRIBUTION_UNAVAILABLE", f"{start} 至 {end} 分配数据不可用")
        if page == 1:
            expected, pages = int(result["count"]), int(result["pages"])
        if (expected != result["count"] or pages != result["pages"] or not 1 <= pages <= 100
                or not 1 <= len(result["data"]) <= 500):
            raise ValueError("分配数据分页异常")
        for item in result["data"]:
            key = (item["SECUCODE"], item["EX_DIVIDEND_DATE"], item["REPORT_DATE"])
            if key in seen:
                raise ValueError("分配数据重复")
            seen.add(key)
            terms = _terms(item, start, end)
            if terms is not None:
                rows.append(terms)
        page += 1
    if len(seen) != expected or not rows:
        raise ValueError("分配截面不完整")
    return rows
