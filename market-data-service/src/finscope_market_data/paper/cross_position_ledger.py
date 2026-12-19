"""Daily, unadjusted main-strategy holdings for cross-study comparisons."""

import json
from hashlib import sha256
from math import isclose
from statistics import fmean

from . import cross_forward_review, forward_attribution
from .alpha_daily import get
from .cross_enrollment import finite
from .engine import money

ARCHIVE = "cross-positions-v1"
FIELDS = ("cash", "receivable", "holdings", "positionValues", "earnedCash")


def snapshot(points):
    return {p["at"][:10]: {k: p[k] for k in FIELDS} for p in points}


def archive_path(root, job, family, phase, sample):
    data = [job, family, phase, sample["capital"], sample["curve"], sample["orders"]]
    identity = sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()
    return root / ARCHIVE / f"{identity}.json"


def roll(holdings, orders):
    """A sale cannot use shares acquired on the same day."""
    sellable = holdings.copy()
    closing = holdings.copy()
    cash_flow = 0.0
    for event in orders:
        if event["action"] != "成交":
            continue
        if not forward_attribution.has_execution_terms(event) or not finite(event["fee"]) or event["fee"] < 0:
            raise ValueError("成交要素无法核对")
        code, n = event["code"], event["quantity"]
        if (
            not isinstance(code, str)
            or len(code) != 6
            or not code.isascii()
            or not code.isdigit()
            or type(n) is not int
        ):
            raise ValueError("证券代码或股数无效")
        if event["side"] == "SELL":
            if sellable.get(code, 0) < n:
                raise ValueError("卖出股数超过前收盘持仓")
            sellable[code] -= n
            n = -n
        closing[code] = closing.get(code, 0) + n
        if not closing[code]:
            del closing[code]
        cash_flow = money(cash_flow - money(n * event["price"]) - event["fee"])
    return closing, cash_flow


def funds_after(funds, holdings, flow, income):
    """Bridge total cash plus outstanding dividends from actual fills and ex-date accruals."""
    if (
        not isinstance(income, dict)
        or not income.keys() <= holdings.keys()
        or not all(finite(v) and v >= 0 for v in income.values())
    ):
        raise ValueError("未核实的现金权益")
    return money(funds + flow + sum(income.values()))


def verify(sample, events, marks):
    if list(marks) != [p[0] for p in sample["curve"]] or len(events) + 1 != len(marks):
        raise ValueError("持仓账本与净值日期不一致")
    holdings, cash, exposure = {}, sample["capital"], []
    for (day, value, _), orders in zip(sample["curve"], [[], *events], strict=True):
        point = marks[day]
        previous = holdings
        holdings, flow = roll(previous, orders)
        cash = funds_after(cash, previous, flow, point["earnedCash"])
        if point["holdings"] != holdings:
            raise ValueError(f"{day} 成交与收盘股数不符")
        if not finite(value) or value <= 0:
            raise ValueError("无有效净值")
        equity = money(value * sample["capital"])
        if (
            not cross_forward_review.valid_close({**point, "equity": equity})
            or min(point["cash"], point["receivable"]) < 0
            or money(point["cash"] + point["receivable"]) != cash
        ):
            raise ValueError(f"{day} 持仓、现金或应收权益未核平")
        exposure.append(sum(point["positionValues"].values()) / equity)
    metrics = sample["strategy"]
    if (
        len(holdings) != metrics["holdings"]
        or sum(len(p["holdings"]) for p in marks.values()) != metrics["heldMarks"]
        or metrics["exposureDays"] != len(exposure)
        or not isclose(fmean(exposure), metrics["meanExposure"], abs_tol=1e-8)
    ):
        raise ValueError("持仓记录与原研究持股次数或平均仓位不符")


def read(root, job, family, phase, sample, events):
    marks = sample.get("positionLedger")
    rebuilt = marks is None
    if rebuilt:
        marks = get(archive_path(root, job, family, phase, sample))
    if marks is None:
        raise ValueError("缺少经原账本核验的收盘持仓")
    if not isinstance(marks, dict):
        raise TypeError("收盘持仓档案格式错误")
    verify(sample, events, marks)
    return marks, rebuilt
