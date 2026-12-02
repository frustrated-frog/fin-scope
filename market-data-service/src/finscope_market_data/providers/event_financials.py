"""Annual CNY earnings and sales with separately dated publication and revision."""

from datetime import date
from .research_history import URL, numeric
from .base import ProviderError


async def annual(http, year):
    columns = "SECUCODE,REPORTDATE,NOTICE_DATE,UPDATE_DATE,PARENT_NETPROFIT,TOTAL_OPERATE_INCOME,XSMLL"
    params = dict(
        reportName="RPT_LICO_FN_CPD",
        columns=columns,
        filter=f"(REPORTDATE='{year}-12-31')(SECURITY_TYPE_CODE=\"058001001\")",
        pageSize=500,
        sortColumns="SECUCODE",
        sortTypes="1",
        source="WEB",
        client="WEB",
    )
    records = {}
    seen = set()
    page = 1
    while True:
        payload = await http.get_json(
            "EASTMONEY_ANNUAL_EVENTS", URL, params=dict(params, pageNumber=page)
        )
        table = payload.get("result")
        if not payload.get("success") or not table or not 1 <= table["pages"] <= 100:
            raise ProviderError("HISTORY_UNAVAILABLE", "年度盈利截面不可用")
        if page == 1:
            count, pages = table["count"], table["pages"]
        if count != table["count"] or pages != table["pages"]:
            raise ValueError("财报分页在读取中变化")
        for row in table["data"]:
            symbol = row["SECUCODE"]
            if symbol in seen or row["REPORTDATE"][:10] != f"{year}-12-31":
                raise ValueError("年度财报重复或错期")
            seen.add(symbol)
            if not row["NOTICE_DATE"] or not row["UPDATE_DATE"]:
                continue
            avail = max(row["NOTICE_DATE"], row["UPDATE_DATE"])[:10]
            if date.fromisoformat(avail) <= date(year, 12, 31):
                continue
            records[symbol.split(".")[0]] = dict(
                year=year,
                available=avail + "T23:59:59",
                sales=numeric(row["TOTAL_OPERATE_INCOME"]),
                profit=numeric(row["PARENT_NETPROFIT"]),
                grossMargin=numeric(row.get("XSMLL"), 100),
            )
        if page == pages:
            break
        page += 1
    if len(seen) != count:
        raise ValueError("财报分页未完整")
    return records
