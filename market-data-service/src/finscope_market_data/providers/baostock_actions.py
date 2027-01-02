"""Bounded public ex-right-date verification; adjustment is not total return."""
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
import math
import re
import subprocess
import sys

from finscope_market_data.providers.baostock_session import check_access, cooling_down
from finscope_market_data.providers.base import ProviderError

FIELDS = ('code', 'dividOperateDate', 'foreAdjustFactor', 'backAdjustFactor', 'adjustFactor')


class BaostockActionProvider:
    source = 'BAOSTOCK_ADJUST_FACTOR'

    @property
    def paused(self):
        return cooling_down()

    def fetch(self, code, start, end):
        if not re.fullmatch(r'(?:(?:60\d{4}|68[89]\d{3})\.SH|(?:00|30)\d{4}\.SZ)', code) or start > end:
            raise ValueError('公司行为查询参数无效')
        check_access()
        try:
            result = subprocess.run([sys.executable, '-m', 'finscope_market_data.providers.baostock_worker',
                code, str(start), str(end), 'actions'], capture_output=True, text=True, timeout=30, check=False)
            if result.returncode:
                check_access(result.returncode)
                raise ValueError('Source unavailable')
            return self.parse(json.loads(result.stdout), code, start, end)
        except (subprocess.TimeoutExpired, ValueError, KeyError, TypeError) as error:
            raise ProviderError('ACTIONS_UNAVAILABLE', '公司行为核验源暂不可用，保留未知状态') from error

    @staticmethod
    def parse(payload, code, start, end):
        if payload.get('fields') != list(FIELDS) or not isinstance(payload.get('rows'), list) or len(payload['rows']) > 100:
            raise ValueError('公司行为字段或数量异常')
        dates = set()
        for row in payload['rows']:
            if len(row) != len(FIELDS) or row[0] != code[-2:].lower() + '.' + code[:6]:
                raise ValueError('公司行为证券代码不匹配')
            day = date.fromisoformat(row[1])
            if not start <= day <= end or any(not math.isfinite(float(v)) or float(v) <= 0 for v in row[2:]):
                raise ValueError('公司行为日期或复权因子无效')
            dates.add(str(day))
        result = {'instrumentCode': code, 'fromDate': str(start), 'throughDate': str(end),
                  'exDates': sorted(dates), 'source': 'BAOSTOCK_ADJUST_FACTOR', 'status': 'COVERED'}
        details = [item for row in payload.get("dividends", []) if (item := cash_distribution(row, code, dates))]
        if details:
            result["dividends"] = details
        return result


def cash_distribution(row, code, dates):
    """Only unambiguous, implemented, gross cash distributions. Never derive cash from a factor."""
    if not isinstance(row, dict) or row.get("code") != code[-2:].lower() + "." + code[:6]:
        return None
    try:
        ex = row["dividOperateDate"]
        if ex not in dates or not (date.fromisoformat(row["dividRegistDate"]) < date.fromisoformat(ex)
                                   <= date.fromisoformat(row["dividPayDate"])):
            return None
        text = row["dividCashStock"].strip()
        amount = re.fullmatch(r"10派([0-9]+(?:[.][0-9]+)?)元(?:[（(][^送转配]*[）)])?", text)
        printed = row["dividCashPsBeforeTax"]
        cash = Decimal(printed)
        if not amount or not cash.is_finite() or cash <= 0:
            return None
        gross = Decimal(amount[1]) / 10
        # The six-place per-share field can lose the last digit of an explicit gross per-ten quote.
        if cash != gross and not (re.fullmatch(r"[0-9]+\.[0-9]{6}", printed)
                                  and re.fullmatch(r"[0-9]+\.[0-9]{6}", amount[1])
                                  and re.search(r"元[（(]含税[，,）)]", text)
                                  and gross.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP) == cash):
            return None
        if any(Decimal(row[k] or "0") != 0 for k in ("dividStocksPs", "dividReserveToStockPs")):
            return None
        return dict(ex_date=ex, pay_date=row["dividPayDate"], dividend_per_share=float(gross), per_share_bonus=0.,
                    currency="CNY", source="BAOSTOCK_DIVIDEND_BEFORE_TAX")
    except (ValueError, KeyError, AttributeError, TypeError, InvalidOperation):
        return None
