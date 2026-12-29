from types import SimpleNamespace as NS
import pytest
from finscope_market_data.paper.alpha_forward_prices import compatible_bars, merge, ForwardTape
from finscope_market_data.providers.base import ProviderError
from finscope_market_data.providers.tdx_package import TdxDailyPackageService


def bar(close=10, previous_close=10):
    return NS(open=close, low=close, high=close, close=close, previous_close=previous_close, volume=100, amount=1000)


def test_equity_session_keeps_benchmark_separate_from_same_code_in_shenzhen(tmp_path, monkeypatch):
    from dataclasses import replace
    from test_tdx_package import DAY, package
    from finscope_market_data.paper.alpha_forward_prices import equity_session

    calls = []
    def fetch(self, day):
        calls.append(day)
        assert self.a_shares_only and self.extra_symbols == {("SH", "000300")}
        self.minimum_a_shares = 1
        with pytest.raises(ProviderError, match="覆盖不足"):
            self._checked_parse(package(sh_code="000300"), day)
        index, stock, bj = self._parse(package(sh_code="000300"), day, a_shares_only=True,
                                       closes_only=False, extra_symbols=self.extra_symbols)
        return [replace(stock, symbol=stock.symbol.model_copy(update={"code": "000300"})), index, bj]

    monkeypatch.setattr(TdxDailyPackageService, "fetch", fetch)
    stocks, index = equity_session(tmp_path, str(DAY))
    assert calls == [DAY] and index == 11
    assert list(stocks) == ["000300"] and stocks["000300"].close == 9


def test_supplements_only_same_basis_and_no_dividend_or_split_or_native_override():
    before = dict(a=bar(), b=bar(), corp=bar(), adjusted=bar(), nodata=bar())
    current = dict(a=bar(), b=bar(), corp=bar(9, 9), adjusted=bar(), nodata=bar())
    prior = {**before, 'adjusted':bar(8)}
    current['nodata'].volume = 0
    native = {'a':bar()}
    rows, n, good = compatible_bars(before, current, prior, native, min_checks=1)
    assert rows == dict(b=[10, 10, 10, 10, 100, 1000]) and n == good == 1
    native['b'] = bar(8)
    merge(native, rows)
    assert native['b'].close == 8
    with pytest.raises(ValueError):
        compatible_bars(before,current,prior,{'a':bar(7)},min_checks=1)
    with pytest.raises(ValueError):
        compatible_bars(before,current,prior,{})


def test_uses_verified_raw_prices_then_original_raw_provider(monkeypatch,tmp_path):
    from finscope_market_data.paper import alpha_forward_prices as m
    calls = []
    def day(root, date):
        calls.append(date)
        return {'600001':bar(11)}
    monkeypatch.setattr(m,'equity_closes',day)
    tape=ForwardTape(tmp_path, NS(errors={},close=lambda *_:9))
    assert tape.close('600001','d') == 11 and tape.close('600007','d') == 9 and calls == ['d']


def test_a_share_scope_ignores_nonstock_breadth_statistics_but_rejects_broken_stock():
    import io, zipfile, struct
    from test_tdx_package import DAY, package
    with zipfile.ZipFile(io.BytesIO(package())) as original:
        entries = {k:original.read(k) for k in original.namelist()}
    code = bytearray(entries['sh261012.cod'])
    bars = bytearray(entries['sh261012.md1'])
    code[:6] = b'880006'
    struct.pack_into('<H',code,32,1)
    struct.pack_into('<5d',bars,4,10,1,90,3,89)
    entries['sh261012.cod'] += code
    entries['sh261012.md1'] += bars
    def encode():
        out = io.BytesIO()
        with zipfile.ZipFile(out,'w') as z:
            for k,v in entries.items():
                z.writestr(k,v)
        return out.getvalue()
    with pytest.raises(ProviderError):
        TdxDailyPackageService.parse(encode(),DAY)
    assert len(TdxDailyPackageService.parse(encode(),DAY,a_shares_only=True)) == 3
    code[:6] = b'600123'
    entries['sh261012.cod'] = entries['sh261012.cod'][:150] + code
    with pytest.raises(ProviderError):
        TdxDailyPackageService.parse(encode(),DAY,a_shares_only=True)
