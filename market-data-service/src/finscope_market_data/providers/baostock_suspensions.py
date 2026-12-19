"""Verify a missing session against a raw daily trading-status record, independently of minute bars."""
from datetime import date
import json
from math import isfinite
import re
import subprocess
import sys

from .baostock_session import check_access
from .base import ProviderError

FIELDS = ("date", "code", "open", "high", "low", "close", "volume", "amount", "adjustflag", "tradestatus")


class BaostockSuspensionProvider:
    source = "BAOSTOCK_RAW_TRADE_STATUS"

    def fetch(self, symbol: str, day: date):
        if not re.fullmatch(r"(?:(?:60|68)\d{4}\.SH|(?:00|30)\d{4}\.SZ)", symbol):
            raise ValueError("停牌核验证券代码无效")
        check_access()
        try:
            result = subprocess.run([sys.executable, "-m", "finscope_market_data.providers.baostock_worker",
                                     symbol, str(day), str(day), "status"],
                                    capture_output=True, text=True, timeout=20, check=True)
            payload = json.loads(result.stdout)
            if self.confirmed_close(payload, symbol, day) is not None:
                return payload
        except subprocess.CalledProcessError as exc:
            check_access(exc.returncode)
            raise ProviderError("STATUS_UNAVAILABLE", "交易状态暂不可核实") from exc
        except (subprocess.SubprocessError, OSError, ValueError) as exc:
            raise ProviderError("STATUS_UNAVAILABLE", "交易状态暂不可核实") from exc
        return None

    @staticmethod
    def confirmed_close(payload, symbol, day):
        if not isinstance(payload, dict) or payload.get("fields") != list(FIELDS):
            return None
        rows = payload.get("rows")
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], list) or len(rows[0]) != len(FIELDS):
            return None
        row = dict(zip(FIELDS, rows[0]))
        code = symbol[-2:].lower() + "." + symbol[:6]
        if (row["code"] != code or row["date"] != str(day) or row["adjustflag"] != "3"
                or row["tradestatus"] != "0"):
            return None
        try:
            prices = [float(row[k]) for k in ("open", "high", "low", "close")]
            if (not all(isfinite(v) and v > 0 and v == prices[0] for v in prices)
                    or any(float(row[k] if row[k] != "" else 0) != 0 for k in ("volume", "amount"))):
                return None
        except (TypeError, ValueError):
            return None
        return prices[-1]
