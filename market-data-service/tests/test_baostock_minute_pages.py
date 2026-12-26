"""Exercise the pinned SDK's page transitions with no connection to the quote source."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import baostock
import pytest
from baostock.common import contants as constants
from baostock.data import resultset

from finscope_market_data.providers import baostock_worker
from finscope_market_data.providers.baostock_minutes import FIELDS

PAGE_SIZE = constants.BAOSTOCK_PER_PAGE_COUNT


def response(number, count):
    body = constants.MESSAGE_SPLIT.join([
        '0', '', 'history', 'test', str(number), str(PAGE_SIZE),
        json.dumps({'record': [[number]] * count}),
    ])
    header = resultset.msgheader.to_message_header(constants.MESSAGE_TYPE_GETKDATAPLUS_REQUEST, len(body))
    return header + body + '\n'


@pytest.fixture
def sdk(monkeypatch):
    page = resultset.ResultData()
    page.error_code = '0'
    page.fields = list(FIELDS)
    page.data = [[1]] * PAGE_SIZE
    page.msg_type = constants.MESSAGE_TYPE_GETKDATAPLUS_REQUEST
    page.cur_page_num = '1'
    page.msg_body = constants.MESSAGE_SPLIT.join(['history', 'test', '1', str(PAGE_SIZE)])
    send = Mock()
    logout = Mock()
    monkeypatch.setattr(resultset.sock, 'send_msg', send)
    monkeypatch.setattr(baostock_worker, 'socket', SimpleNamespace(setdefaulttimeout=Mock()))
    monkeypatch.setattr(baostock, 'login', lambda: SimpleNamespace(error_code='0'))
    monkeypatch.setattr(baostock, 'logout', logout)
    monkeypatch.setattr(baostock, 'query_history_k_data_plus', lambda *args, **kwargs: page)
    yield page, send
    logout.assert_called_once_with()


def download():
    return baostock_worker.download('600000.SH', '2025-01-01', '2025-12-31')


@pytest.mark.parametrize('missing', [None, ''])
def test_interrupted_minute_pages_cannot_be_saved_as_complete_history(sdk, missing):
    page, send = sdk
    send.side_effect = [response(2, PAGE_SIZE), missing]
    with pytest.raises(RuntimeError, match='Incomplete minute history'):
        download()
    # This is the silent failure case in 0.9.4. The last successful page and status survive.
    assert page.error_code == '0'
    assert send.call_count == 2


@pytest.mark.parametrize('count', [0, 19])
def test_confirmed_end_may_be_exactly_on_a_page_boundary(sdk, count):
    _, send = sdk
    send.return_value = response(2, count)
    payload = download()
    assert payload == {'fields': list(FIELDS), 'rows': [[1]] * PAGE_SIZE + [[2]] * count}
    send.assert_called_once()


@pytest.mark.parametrize('count', [0, 48])
def test_short_or_empty_first_page_needs_no_extra_request(sdk, count):
    page, send = sdk
    page.data = page.data[:count]
    assert len(download()['rows']) == count
    send.assert_not_called()
