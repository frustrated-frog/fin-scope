"""Private SDK subprocess. Only structured, bounded data is sent to the parent."""
from contextlib import redirect_stdout
import json
import os
import socket
import sys

from finscope_market_data.providers.baostock_minutes import FIELDS, MAX_BARS
from finscope_market_data.providers.baostock_session import login


def download(code, start, end, mode='minutes'):
    import baostock as bs
    from baostock.common.contants import BAOSTOCK_PER_PAGE_COUNT

    socket.setdefaulttimeout(8)
    with open(os.devnull, 'w') as quiet, redirect_stdout(quiet):
        login(bs)
        try:
            if mode == 'actions':
                result = bs.query_adjust_factor(code[-2:].lower() + '.' + code[:6], start_date=start, end_date=end)
            elif mode == 'status':
                from finscope_market_data.providers.baostock_suspensions import FIELDS as STATUS_FIELDS
                result = bs.query_history_k_data_plus(code[-2:].lower() + '.' + code[:6], ','.join(STATUS_FIELDS),
                    start_date=start, end_date=end, frequency='d', adjustflag='3')
            elif mode == 'minutes':
                result = bs.query_history_k_data_plus(code[-2:].lower() + '.' + code[:6], ','.join(FIELDS),
                    start_date=start, end_date=end, frequency='5', adjustflag='3')
            else:
                raise ValueError('Unknown query mode')
            fields = result.fields
            rows = []
            while result.error_code == '0' and result.next():
                rows.append(result.get_row_data())
                if len(rows) > MAX_BARS:
                    raise ValueError('Historical source exceeded row limit')
            if result.error_code != '0':
                raise RuntimeError('Historical source query failed')
            # In SDK 0.9.4 a lost next-page reply also returns False with error_code '0'.
            # A confirmed end replaces the full page with a short or empty one.
            if mode == 'minutes' and len(result.data) == BAOSTOCK_PER_PAGE_COUNT:
                raise RuntimeError('Incomplete minute history')
            payload = {'fields': fields, 'rows': rows}
            if mode == 'actions' and rows:
                symbol = code[-2:].lower() + '.' + code[:6]
                payload['dividends'] = dividend_rows(bs, symbol, {r[1][:4] for r in rows})
            return payload
        finally:
            bs.logout()


def dividend_rows(bs, symbol, years):
    # Missing distribution terms must not invalidate the independent ex-date check.
    items = []
    for year in sorted(years, reverse=True)[:3]:
        try:
            result = bs.query_dividend_data(symbol, year=year, yearType="operate")
            yearly = []
            while result.error_code == "0" and result.next():
                yearly.append(dict(zip(result.fields, result.get_row_data(), strict=True)))
                if len(yearly) > 20:
                    return items
            if result.error_code == "0":
                items.extend(yearly)
        except (OSError, ValueError, TypeError, RuntimeError):
            continue
    return items


if __name__ == '__main__':
    try:
        print(json.dumps(download(*sys.argv[1:]), allow_nan=False))
    except Exception:
        # Do not forward SDK diagnostics, account details or unbounded responses.
        sys.exit(1)
