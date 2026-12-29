from copy import deepcopy
from types import SimpleNamespace

import pytest

from finscope_market_data.long_horizon import dividend_payments as model, quality_accounts, verify
from test_long_horizon_execution import Account, CODE, COLUMNS, OPEN, Order, SIGNAL, tape

EX, PAY = "2023-08-29", "2023-08-30"
TERM = dict(code=CODE, notice=SIGNAL, record=OPEN, ex=EX, verified=True, shares=0., cash=.1)
ROW = dict(code="sh." + CODE, dividOperateDate=EX, dividPayDate=PAY, dividRegistDate=OPEN,
           dividPlanDate=SIGNAL, dividCashStock="10派1元（含税）", dividCashPsBeforeTax="0.1",
           dividStocksPs="", dividReserveToStockPs="0")


@pytest.mark.parametrize("terms,rows,status", [
    ([], [ROW], "primary"), ([dict(TERM, verified=False)], [ROW], "primary"),
    ([dict(TERM, code="600002")], [ROW], "primary"),
    ([dict(TERM, shares=.1)], [ROW], "mixed"), ([TERM], [], "missing"),
    ([TERM], [ROW, ROW], "duplicate"), ([TERM], [dict(ROW, dividPayDate=OPEN)], "terms"),
    ([TERM], [dict(ROW, dividStocksPs="0.5")], "terms"), ([TERM], [dict(ROW, code="sz.000001")], "terms"),
    ([TERM], [dict(ROW, dividCashStock="10派2元")], "terms"), ([dict(TERM, cash=.100001)], [ROW], "amount"),
    ([TERM], [dict(ROW, dividPlanDate="")], "notice"), ([TERM], [dict(ROW, dividPlanDate=PAY)], "record"),
    ([TERM], [dict(ROW, dividRegistDate=SIGNAL)], "record"),
    ([TERM], [dict(ROW, dividPayDate="2023-08-31")], "calendar"),
])
def test_uncertain_payment_is_unavailable(terms, rows, status):
    assert model.match(EX, CODE, terms, rows, {EX, PAY}) == (status, None)


def carry(pay):
    data = tape()
    data.codes = (CODE,)
    data.actions[EX, CODE] = [TERM]
    bars = data.bars[2:]
    bars["previous"] = bars["opening"] = bars["close"] = 9.9
    rows = [dict(ROW, dividPayDate=pay)] if pay else []
    payments = model.Payments([(EX, CODE)], {"sh.600001/2023": rows}, data.days)
    payments.register(data, 0, 2)
    account = Account(4000)
    path = SimpleNamespace(key="original", case="base", capital=4000, account=account,
                           selections=[dict(day=SIGNAL, targets=[CODE]), dict(day=OPEN, targets=[])])
    for i, orders in enumerate(([Order(SIGNAL, CODE, 100, True)], [Order(OPEN, CODE, 100, False)], []), 1):
        account.step(data, COLUMNS, i, orders)
        payments.after_close(path)
    assert payments.evidence()[0][-1] == pay and not account.positions
    return data, payments, quality_accounts.record(path)


def test_payment_after_sale_moves_only_yesterdays_entitlement_and_does_not_create_new_pnl():
    data, payments, delayed = carry(PAY)
    _, _, unknown = carry(None)
    _, _, immediate = carry(EX)
    assert delayed["orders"] == unknown["orders"] == immediate["orders"]
    assert delayed["curve"][:2] == unknown["curve"][:2]
    assert delayed["curve"][1]["receivable"] == 8
    assert immediate["curve"][1]["settled"] == delayed["curve"][2]["settled"] == 8
    assert delayed["curve"][2]["cash"] == pytest.approx(unknown["curve"][2]["cash"] + 8)
    assert delayed["curve"][2]["receivable"] == 0
    assert delayed["contributions"] == immediate["contributions"] == unknown["contributions"]
    counters = verify.account(delayed, data, 0, paydays=payments.paydays)
    assert counters["settledCents"] == 800 and counters["payments"] == 1
    verify.account(unknown, data, 0)
    with pytest.raises(ValueError, match="股息派发"):
        verify.account(immediate, data, 0, paydays=payments.paydays)
    with pytest.raises(ValueError, match="股息派发"):
        verify.account(delayed, data, 0)
    tampered = deepcopy(delayed)
    tampered["curve"][-1]["settled"] -= .01
    with pytest.raises(ValueError, match="股息派发"):
        verify.account(tampered, data, 0, paydays=payments.paydays)


def test_pending_crosses_the_segment_boundary_but_cannot_leak_to_another_case():
    payments = model.Payments([(EX, CODE)], {"sh.600001/2023": [ROW]}, [EX, PAY])
    data = tape()
    data.actions[EX, CODE] = [TERM]
    with pytest.raises(ValueError, match="未核对"):
        payments.evidence()
    payments.register(data, 0, 2)
    with pytest.raises(ValueError, match="重复"):
        payments.register(data, 0, 2)
    book = SimpleNamespace(curve=[dict(day=EX, actions=1)], events=[dict(day=EX, code=CODE, credited=1.23)])
    path = SimpleNamespace(key="original", case="base", account=book)
    payments.after_close(path)
    book.curve.append(dict(day=PAY))
    payments.after_close(SimpleNamespace(key="original", case="delay", account=book))
    assert "settled" not in book.curve[-1]
    with pytest.raises(ValueError, match="未派发"):
        payments.evidence()
    book.cash, book.receivable = 5.51, 2.06
    payments.after_close(path)
    with pytest.raises(ValueError, match="已入账"):
        payments.after_close(path)
    assert (book.cash, book.receivable) == (6.74, .83)
    assert payments.evidence() == [[EX, CODE, "confirmed", PAY]]


def test_same_day_dividend_is_not_spendable_at_the_open():
    data = tape()
    data.codes = (CODE,)
    data.actions[EX, CODE] = [TERM]
    bars = data.bars[2:]
    bars["previous"] = bars["opening"] = bars["close"] = 9.9
    payments = model.Payments([(EX, CODE)], {"sh.600001/2023": [dict(ROW, dividPayDate=EX)]}, data.days)
    payments.register(data, 0, 3)
    account = Account(1998)
    path = SimpleNamespace(key="original", case="base", capital=1998, account=account,
                           selections=[dict(day=d, targets=[CODE]) for d in data.days[:-1]])
    for i, previous in enumerate(data.days[:-1], 1):
        account.step(data, COLUMNS, i, [Order(previous, CODE, 100, True)])
        payments.after_close(path)
    assert [e["filled"] for e in account.events if e["kind"] == "BUY"] == [100, 0, 100]
    assert account.curve[1]["settled"] == 8
    assert verify.account(quality_accounts.record(path), data, 0, paydays=payments.paydays)["fills"] == 2
