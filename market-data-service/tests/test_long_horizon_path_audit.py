import pytest

from finscope_market_data.long_horizon import path_audit as audit


def purchase():
    return [dict(code="600380", day="2018-09-03", kind="BUY", filled=1000),
            dict(code="600380", day="2018-10-08", kind="SELL", filled=0),
            dict(code="600380", day="2018-10-16", kind="UNEXPLAINED", prior=9.24, reference=8.36,
                 credited=0., bonus=0)]


def test_rights_check_never_changes_any_shares_cash_or_flag():
    orders = purchase()
    assert audit.rights(orders) == 1000
    book = dict(orders=orders, curve=[dict(unresolved=1, longGaps=3, stale=2)])
    assert audit.status(book, dict(pending=6)) == dict(rights=1, gaps=1, stale=1, flagged=1)
    assert orders == purchase()
    with pytest.raises(ValueError, match="未核平"):
        audit.status(book, dict(pending=5))


@pytest.mark.parametrize("change", [dict(prior=9.23), dict(reference=8.37), dict(credited=1.), dict(bonus=1),
                                    dict(code="000001"), dict(day="2018-10-17"), dict(kind="CONFLICT")])
def test_rights_reject_different_prices_terms_dates_and_credits(change):
    orders = purchase()
    orders[-1].update(change)
    with pytest.raises(ValueError, match="条款"):
        audit.rights(orders)


def test_sales_during_halt_duplicate_events_and_unexplained_write_down_rejected():
    orders = purchase()
    orders[1]["filled"] = 100
    with pytest.raises(ValueError, match="持仓"):
        audit.rights(orders)
    with pytest.raises(ValueError, match="额外"):
        audit.rights(purchase() * 2)
    with pytest.raises(ValueError, match="减记"):
        audit.status(dict(orders=[], curve=[dict(writeDowns=1)]), dict(pending=1))


def test_clear_windows_require_both_accounts_and_month_count_ignores_partial_month():
    def row(x, y):
        return dict(OVERNIGHT=dict(net=.2, flagged=x), BALANCED=dict(net=.1, flagged=y))

    part = dict(metrics={"OVERNIGHT": dict(base=dict(net=.15)), "BALANCED": dict(base=dict(net=.10))},
                attribution={"OVERNIGHT": dict(gains=[["600380", 25000.]])},
                months=[dict(nets=dict(OVERNIGHT=.02, BALANCED=.01), complete=v) for v in (True, False)],
                windows=[dict(cash=row(0, 0), carry=row(0, 1)), dict(cash=row(1, 0), carry=row(1, 1))])
    result = audit.review(part, [dict(left="OVERNIGHT", right="BALANCED")])
    assert result["positiveMonths"] == 1 and result["edgeLessLargest"] == pytest.approx(-.05)
    assert result["clear"] == dict(cash=dict(comparable=1, wins=1), carry=dict(comparable=0, wins=0))
