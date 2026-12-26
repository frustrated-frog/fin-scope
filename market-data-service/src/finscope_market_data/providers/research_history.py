"""Paginated Eastmoney daily valuations and periodic earnings releases."""
from datetime import date
import math

from .base import ProviderError

URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
STATEMENTS = {
    "operatingCashFlow": ("RPT_F10_FINANCE_GCASHFLOW", "NETCASH_OPERATE"),
    "netProfit": ("RPT_F10_FINANCE_GINCOME", "NETPROFIT"),
    "totalAssets": ("RPT_F10_FINANCE_GBALANCE", "TOTAL_ASSETS"),
}
COLUMNS = {
    "valuation": "SECUCODE,SECURITY_NAME_ABBR,TRADE_DATE,TOTAL_MARKET_CAP,PE_TTM,PB_MRQ",
    "filing": "SECUCODE,SECURITY_NAME_ABBR,REPORTDATE,NOTICE_DATE,UPDATE_DATE,WEIGHTAVG_ROE,YSTZ,SJLTZ",
}


def numeric(value, scale=1):
    if value is None or value == "-":
        return None
    number = float(value) / scale
    return number if math.isfinite(number) else None


async def partition(http, kind, day):
    valuation = kind == "valuation"
    statement = STATEMENTS.get(kind)
    field = "TRADE_DATE" if valuation else "REPORT_DATE" if statement else "REPORTDATE"
    filters = f"({field}='{day}')"
    if not valuation:
        filters += '(SECURITY_TYPE_CODE="058001001")'
    if statement:
        report, metric = statement
        columns = f"SECUCODE,REPORT_DATE,NOTICE_DATE,UPDATE_DATE,{metric}"
        filters += '(CURRENCY="CNY")'
    else:
        report = "RPT_VALUEANALYSIS_DET" if valuation else "RPT_LICO_FN_CPD"
        columns = COLUMNS[kind]
    items = await _section(http, report, field, filters, columns, day)
    rows = []
    for code, item in items:
        if valuation:
            rows.append((code, item["SECURITY_NAME_ABBR"], numeric(item["TOTAL_MARKET_CAP"]),
                         numeric(item["PE_TTM"]), numeric(item["PB_MRQ"])))
        elif item.get("NOTICE_DATE") and item.get("UPDATE_DATE"):
            announced = date.fromisoformat(item["NOTICE_DATE"][:10])
            revision = max(announced, date.fromisoformat(item["UPDATE_DATE"][:10]))
            if statement and announced >= day:
                rows.append((code, str(announced), str(revision), numeric(item[metric])))
            elif announced >= day:
                rows.append((code, item["SECURITY_NAME_ABBR"], str(announced), str(revision),
                             numeric(item["WEIGHTAVG_ROE"], 100), numeric(item["YSTZ"], 100),
                             numeric(item["SJLTZ"], 100)))
    if not rows:
        raise ValueError("历史截面行数不完整")
    return rows


async def early_valuation(http, day):
    """One section supplies both the prior earnings ranks and the reporting availability masks."""
    fields = "TOTAL_MARKET_CAP,PS_TTM,PE_TTM,PCF_OCF_TTM,PB_MRQ"
    rows = await _section(http, "RPT_VALUEANALYSIS_DET", "TRADE_DATE", f"(TRADE_DATE='{day}')",
                          "SECUCODE,TRADE_DATE," + fields, day)
    return {code: [numeric(item[k]) for k in fields.split(",")] for code, item in rows}


async def quality_partition(http, kind, day):
    """Include statement scope, dated amounts and market ratios without altering shared storage."""
    if kind == "ratios":
        columns = "TOTAL_MARKET_CAP,PS_TTM,PE_TTM,PCF_OCF_TTM"
        items = await _section(http, "RPT_VALUEANALYSIS_DET", "TRADE_DATE", f"(TRADE_DATE='{day}')",
                               "SECUCODE,TRADE_DATE," + columns, day)
        return {code: [numeric(row[k]) for k in columns.split(",")] for code, row in items}
    if kind not in ("income", "cash"):
        raise ValueError("未知质量成长数据类型")
    report, metric = STATEMENTS["netProfit" if kind == "income" else "operatingCashFlow"]
    fields = ["TOTAL_OPERATE_INCOME", metric] if kind == "income" else [metric]
    columns = "SECUCODE,REPORT_DATE,ORG_TYPE,CURRENCY,NOTICE_DATE,UPDATE_DATE," + ",".join(fields)
    filters = f"(REPORT_DATE='{day}')" + '(SECURITY_TYPE_CODE="058001001")(CURRENCY="CNY")'
    items = await _section(http, report, "REPORT_DATE", filters, columns, day)
    rows = {}
    for code, row in items:
        if row["CURRENCY"] != "CNY":
            raise ValueError("非人民币财报")
        dates = [str(date.fromisoformat(row[k][:10])) if row[k] else None for k in ("NOTICE_DATE", "UPDATE_DATE")]
        rows[code] = [*dates, row["ORG_TYPE"], *(numeric(row[k]) for k in fields)]
    return rows


async def _section(http, report, field, filters, columns, day):
    params = dict(reportName=report, filter=filters, columns=columns, sortColumns="SECUCODE", sortTypes="1",
                  pageSize=500, source="WEB", client="WEB")
    page, expected, pages = 1, None, 1
    seen, rows = set(), []
    while page <= pages:
        payload = await http.get_json("EASTMONEY_RESEARCH", URL, params=dict(params, pageNumber=page))
        result = payload.get("result")
        if not result or not payload.get("success"):
            raise ProviderError("HISTORY_UNAVAILABLE", f"{day} 数据源尚未提供完整截面")
        if page == 1:
            expected, pages = int(result["count"]), int(result["pages"])
        if (expected != result["count"] or pages != result["pages"] or not 1 <= pages <= 100
                or not result["data"]):
            raise ValueError("历史截面分页发生变化")
        for item in result["data"]:
            symbol = item["SECUCODE"]
            if symbol in seen or item[field][:10] != str(day):
                raise ValueError("历史截面含有重复或错期记录")
            seen.add(symbol)
            code, market = symbol.split(".")
            if not (market == "SH" and code.startswith("6") or market == "SZ" and code.startswith(("0", "3"))):
                continue
            rows.append((code, item))
        page += 1
    if len(seen) != expected or not rows:
        raise ValueError("历史截面行数不完整")
    return rows
