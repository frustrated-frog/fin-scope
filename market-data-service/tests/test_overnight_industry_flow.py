from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from finscope_market_data.overnight import industry_flow
from test_overnight_automation import flow


def close(day='2026-09-18', value=-800):
    return {'businessDate': day, 'calculatedAt': day + 'T15:31:12', 'netInflow': {'881123': value, '881234': 0}}


def test_only_previous_trading_day_is_used_after_receipt_and_cannot_be_replaced(flow):
    auto, now, *_ = flow
    batch = industry_flow.FlowArchive.model_validate([close(), close('2026-09-17')])
    assert industry_flow.sync(auto, batch)['inserted'] == 2
    assert industry_flow.sync(auto, industry_flow.FlowArchive.model_validate([close(value=99)]))['inserted'] == 0
    with auto.service.store.connect() as db:
        read = industry_flow.prior
        assert read(db, '2026-09-21', now[0] - timedelta(seconds=1)) is None
        assert read(db, '2026-09-21', now[0])['netInflow'] == close()['netInflow']
        assert read(db, '2026-09-22', now[0]) is None
        db.execute("UPDATE overnight_automation_meta SET payload=replace(payload,'-800','700')")
        assert read(db, '2026-09-21', now[0]) is None


def test_rejects_backfills_non_industries_and_future_dates_as_a_batch(flow):
    auto, *_ = flow
    for fields in [{'calculatedAt': '2026-09-18T14:59:59'}, {'calculatedAt': '2026-09-19T15:30:00'},
                   {'netInflow': {'600000': 5}}, {'netInflow': {'881123': float('inf')}}]:
        with pytest.raises(ValidationError):
            industry_flow.FlowArchive.model_validate([{**close(), **fields}])
    with pytest.raises(ValidationError):
        industry_flow.FlowArchive.model_validate([close(), close()])
    with pytest.raises(ValueError):
        industry_flow.sync(auto, industry_flow.FlowArchive.model_validate([close(), close('2026-09-21')]))
    assert auto.store.get(industry_flow.PREFIX + '2026-09-18') is None


def test_sync_route_keeps_cash_flows_independent_of_ledger(tmp_path):
    from finscope_market_data.app import create_app
    from finscope_market_data.settings import Settings
    client = TestClient(create_app(settings=Settings(data_dir=tmp_path)))
    url = '/v1/quant/overnight/automation/industry-flows'
    response = client.post(url, json=[close('2020-01-02')])
    assert response.status_code == 200 and response.json()['processed'] == response.json()['inserted'] == 1
    assert client.post(url, json=[close('2099-01-01')]).status_code == 422
    assert client.post(url, json=[close(), close()]).status_code == 422
    assert not client.get('/v1/quant/overnight/automation?summary=true').json()['ledgerFresh']
