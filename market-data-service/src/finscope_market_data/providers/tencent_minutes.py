"""Recent minute prices; missing amount is explicit and never estimated."""
import asyncio
import math
from datetime import datetime
from zoneinfo import ZoneInfo

from finscope_market_data.models import DataCapability, MinutePriceBar
from finscope_market_data.providers.base import NoInstrumentData, ProviderError
from finscope_market_data.providers.http import ProviderHttpClient

MINUTE_HOSTS = ("https://ifzq.gtimg.cn", "https://proxy.finance.qq.com/ifzqgtimg")


class TencentMinuteBarProvider:
    provider_code = 'TENCENT_MINUTE_PRICE'
    provider_family = 'TENCENT'
    priority = 4
    capabilities = {DataCapability.MINUTE_BARS}
    max_retries = 0

    def __init__(self, http=None, *, closed_host=None):
        self.http = http or ProviderHttpClient(minimum_interval_seconds=0.15)
        self.requires_minute_close = closed_host is not None
        self.hosts = MINUTE_HOSTS
        if self.requires_minute_close:
            self.hosts = (MINUTE_HOSTS[closed_host],)
            self.priority += closed_host
            self.provider_code = ("TENCENT_MINUTE_PRIMARY", "TENCENT_MINUTE_STANDBY")[closed_host]

    def closed_endpoints(self):
        """Share the HTTP rate limit, but keep a separate circuit for each live route."""
        return [TencentMinuteBarProvider(self.http, closed_host=i) for i in range(len(MINUTE_HOSTS))]

    def supports(self,capability,symbol):
        return capability is DataCapability.MINUTE_BARS and symbol.market.value in {'SH','SZ'} and not symbol.is_market_pulse_index

    async def fetch(self,capability,symbol,**kwargs):
        frequency = int(kwargs.get('frequency',5))
        count = int(kwargs.get('limit',240))
        if frequency not in {1,5,15,30,60} or not 1 <= count <= 320:
            raise ProviderError('INVALID_REQUEST','腾讯分钟周期或数量不支持',False)
        error = None
        for host in self.hosts:
            try:
                return await self.read_host(host, symbol, frequency, count)
            except (ValueError,KeyError,TypeError):
                error = ProviderError('SCHEMA_DRIFT','腾讯分钟线协议无效',False)
            except ProviderError as failure:
                if self.requires_minute_close and failure.error_type == "EMPTY_DATA":
                    raise NoInstrumentData("EMPTY_DATA", "该证券暂无分钟线") from failure
                error = failure
        raise error

    async def read_host(self, host, symbol, frequency, count):
        payload = await self.http.get_json(
            self.provider_code, host + "/appstock/app/kline/mkline",
            params={"param": f"{symbol.prefixed_code},m{frequency},,{count}"},
            headers={"Referer": "https://gu.qq.com/"},
        )
        if payload.get("code") != 0:
            raise ValueError("minute business error")
        return self.parse(payload["data"][symbol.prefixed_code][f"m{frequency}"], symbol, frequency)

    async def opening_bar(self, symbol, target, deadline, clock):
        """Require a fresh response containing the exact completed five-minute bar."""
        attempts = []
        for host in MINUTE_HOSTS:
            started = clock()
            remaining = (deadline - started).total_seconds()
            if remaining <= 0:
                break
            row = dict(source=self.provider_code, host=host, requestedAt=started.isoformat())
            quote = None
            try:
                async with asyncio.timeout(min(4., remaining)):
                    bars = await self.read_host(host, symbol, 5, 6)
                row["latestBar"] = bars[-1].observed_at.isoformat()
                quote = next((bar for bar in bars if bar.observed_at == target), None)
                if quote is None:
                    row["result"] = "首根五分钟线尚未返回"
                elif quote.volume <= 0 or getattr(quote, "estimated_volume", False):
                    row["result"] = "首根五分钟线没有可信成交量"
                    quote = None
                else:
                    row["result"] = "取得合格行情"
            except ProviderError as error:
                row["result"] = error.error_type
            except TimeoutError:
                row["result"] = "请求超时"
            except (ValueError, KeyError, TypeError):
                row["result"] = "行情响应格式异常"
            arrived = clock()
            row["receivedAt"] = arrived.isoformat()
            if arrived >= deadline:
                row["result"] = "行情到达时撮合已截止"
                quote = None
            attempts.append(row)
            if quote is not None:
                return quote, attempts
        return None, attempts

    @staticmethod
    def parse(rows,symbol,frequency):
        if not isinstance(rows,list) or not rows:
            raise ProviderError('EMPTY_DATA','腾讯分钟线暂缺',True)
        result = {}
        for row in rows:
            try:
                if not isinstance(row, list) or len(row) < 6:
                    raise ValueError('minute row layout')
                stamp = datetime.strptime(row[0],'%Y%m%d%H%M').replace(tzinfo=ZoneInfo('Asia/Shanghai'))
                opening,close,high,low,volume = [float(value) for value in row[1:6]]
                if not all(math.isfinite(value) for value in (opening,close,high,low,volume)):
                    raise ValueError('nonfinite prices')
                if min(opening,close,high,low) <= 0 or volume < 0 or high < max(opening,close) or low > min(opening,close):
                    raise ValueError('invalid minute OHLC')
                volume *= 1 if symbol.code.startswith(('688','689')) else 100
                bar = MinutePriceBar(symbol=symbol,observed_at=stamp,frequency_minutes=frequency,
                    open=opening,high=high,low=low,close=close,volume=volume)
                if stamp in result and result[stamp] != bar:
                    raise ValueError('minute conflict')
                result[stamp] = bar
            except (ValueError,TypeError,IndexError) as error:
                raise ProviderError('SCHEMA_DRIFT','腾讯分钟线时间或数值无效',False) from error
        return [result[stamp] for stamp in sorted(result)]

    def warnings_for(self,capability,symbol,data):
        return ['腾讯分钟线只提供最近有限窗口，成交额未提供；近期成交量可能后续回填，不替代真实成交额样本']
