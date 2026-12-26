"""Historical cash equity sessions. Never extend or patch the live trading calendar here."""
from datetime import date, timedelta

from .forecast.trading_calendar import next_session, verified_through

# https://www.sse.com.cn/disclosure/announcement/general/c/c_20210909_5585128.shtml
# https://www.sse.com.cn/disclosure/announcement/general/c/c_20210923_5595625.shtml
# https://www.sse.com.cn/disclosure/announcement/general/c/c_20211220_5662606.shtml
# https://www.sse.com.cn/disclosure/dealinstruc/closed/c/c_20221227_5714459.shtml
# https://www.sse.com.cn/disclosure/dealinstruc/closed/c/c_20231226_5733941.shtml
# https://www.szse.cn/disclosure/notice/t20241223_611283.html
FIRST = date(2021, 9, 1)
_HISTORICAL_CLOSURES = {
    2021: (('09-19', '09-21'), ('10-01', '10-07')),
    2022: (('01-01', '01-03'), ('01-31', '02-06'), ('04-03', '04-05'), ('04-30', '05-04'),
           ('06-03', '06-05'), ('09-10', '09-12'), ('10-01', '10-07')),
    2023: (('01-01', '01-02'), ('01-21', '01-27'), ('04-05', '04-05'), ('04-29', '05-03'),
           ('06-22', '06-24'), ('09-29', '10-06')),
    2024: (('01-01', '01-01'), ('02-09', '02-17'), ('04-04', '04-06'), ('05-01', '05-05'),
           ('06-10', '06-10'), ('09-15', '09-17'), ('10-01', '10-07')),
    2025: (('01-01', '01-01'), ('01-28', '02-04'), ('04-04', '04-06'), ('05-01', '05-05'),
           ('05-31', '06-02'), ('10-01', '10-08')),
}


def sessions(first, last):
    if first > last or first < FIRST or last.year > verified_through():
        raise ValueError('Unsupported historical replay dates')
    current = first
    while current <= last:
        holidays = _HISTORICAL_CLOSURES.get(current.year)
        if holidays:
            key = current.strftime('%m-%d')
            if current.weekday() < 5 and not any(start <= key <= end for start, end in holidays):
                yield str(current)
        elif next_session(current - timedelta(days=1)) == current:
            yield str(current)
        current += timedelta(days=1)
