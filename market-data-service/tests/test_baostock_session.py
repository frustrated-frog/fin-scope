from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from finscope_market_data.models import DataCapability, StockSymbol
from finscope_market_data.providers import baostock_session
from finscope_market_data.providers.baostock_actions import BaostockActionProvider
from finscope_market_data.providers.baostock_daily import BaostockDailyBarProvider
from finscope_market_data.providers.baostock_minutes import (
    BaostockMinuteHistoryProvider,
)
from finscope_market_data.providers.baostock_suspensions import (
    BaostockSuspensionProvider,
)
from finscope_market_data.providers.base import ProviderError


def test_only_specific_sdk_denial_has_distinct_exit_status():
    login = Mock()
    login.return_value.error_code = "0"
    sdk = SimpleNamespace(login=login)
    baostock_session.login(sdk)
    login.return_value.error_code = "10001011"
    with pytest.raises(SystemExit) as failure:
        baostock_session.login(sdk)
    assert failure.value.code == baostock_session.DENIED_EXIT
    login.return_value.error_code = "other"
    with pytest.raises(RuntimeError, match="login failed"):
        baostock_session.login(sdk)


async def test_access_denied_pauses_all_sdk_workers_until_expiry(monkeypatch):
    clock = Mock(return_value=10)
    monkeypatch.setattr(baostock_session, "time", SimpleNamespace(monotonic=clock))
    monkeypatch.setattr(baostock_session, "_retry_at", 0)
    run = Mock(return_value=SimpleNamespace(returncode=baostock_session.DENIED_EXIT))
    monkeypatch.setattr("subprocess.run", run)
    day = date(2026, 12, 18)
    symbol = "601988.SH"
    with pytest.raises(ProviderError) as error:
        BaostockMinuteHistoryProvider().fetch(symbol, datetime(2026, 12, 18, 15))
    assert error.value.error_type == "BAOSTOCK_ACCESS_DENIED" and not error.value.retryable
    with pytest.raises(ProviderError, match="10001011"):
        BaostockActionProvider().fetch(symbol, day, day)
    with pytest.raises(ProviderError, match="10001011"):
        BaostockSuspensionProvider().fetch(symbol, day)
    with pytest.raises(ProviderError, match="10001011"):
        await BaostockDailyBarProvider().fetch(DataCapability.DAILY_BARS, StockSymbol(code="601988", market="SH"))
    run.assert_called_once()
    clock.return_value += baostock_session.COOLDOWN_SECONDS
    run.return_value.returncode = 1
    with pytest.raises(ProviderError) as other:
        BaostockActionProvider().fetch(symbol, day, day)
    assert other.value.error_type == "ACTIONS_UNAVAILABLE" and run.call_count == 2
    baostock_session.check_access()


def test_restoring_a_refusal_does_not_shorten_an_active_pause_or_restart_an_expired_one(monkeypatch):
    now = datetime(2026, 12, 20, 10, 30)
    clock = Mock(return_value=100.)
    monkeypatch.setattr(baostock_session, "time", SimpleNamespace(monotonic=clock))
    monkeypatch.setattr(baostock_session, "_retry_at", 0)
    baostock_session.restore_cooldown(None, now)
    baostock_session.restore_cooldown(now.replace(minute=0), now)
    assert not baostock_session.cooling_down()
    with pytest.raises(ProviderError):
        baostock_session.check_access(baostock_session.DENIED_EXIT)
    baostock_session.restore_cooldown(now.replace(minute=1), now)
    clock.return_value += baostock_session.COOLDOWN_SECONDS - 1
    assert baostock_session.cooling_down()
    clock.return_value += 1
    assert not baostock_session.cooling_down()
