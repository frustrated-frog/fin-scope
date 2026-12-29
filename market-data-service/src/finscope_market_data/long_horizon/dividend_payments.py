"""Independent gross terms and pay-date checks. Never replace the original entitlement."""
from collections import Counter, defaultdict
from datetime import date
from math import isclose

from ..providers.baostock_actions import cash_distribution
from . import payment_source, verify


def match(day, code, terms, rows, sessions):
    if (len(terms) != 1 or not terms[0]["verified"] or terms[0]["ex"] != day
            or terms[0]["code"] != code):
        return "primary", None
    term = terms[0]
    if term["shares"] or term["cash"] <= 0:
        return "mixed", None
    same = [row for row in rows if row["dividOperateDate"] == day]
    if not same:
        return "missing", None
    if len(same) != 1:
        return "duplicate", None
    row = same[0]
    symbol = code + (".SH" if code.startswith("6") else ".SZ")
    detail = cash_distribution(row, symbol, {day})
    if not detail:
        return "terms", None
    if not isclose(detail["dividend_per_share"], term["cash"], abs_tol=1e-12, rel_tol=0):
        return "amount", None
    try:
        notice = date.fromisoformat(row["dividPlanDate"])
    except (KeyError, ValueError, TypeError):
        return "notice", None
    if (not term["notice"] or term["notice"] > term["record"] or row["dividRegistDate"] != term["record"]
            or notice.isoformat() > term["record"]):
        return "record", None
    pay = detail["pay_date"]
    if pay not in sessions:
        return "calendar", None
    return "confirmed", pay


class Payments:
    def __init__(self, events, data, dates):
        self.events = set(events)
        self.data = data
        self.sessions = set(dates)
        self.paydays = {}
        self.reasons = {}
        self.pending = defaultdict(Counter)

    def register(self, tape, start, end):
        for day, code in self.events:
            if not tape.days[start] < day <= tape.days[end]:
                continue
            if (day, code) in self.reasons:
                raise ValueError("派息核对区间重复")
            terms = tape.actions.get((day, code), ())
            rows = self.data[payment_source.key(day, code)]
            status, pay = match(day, code, terms, rows, self.sessions)
            self.reasons[day, code] = status
            if pay:
                self.paydays[day, code] = pay

    def after_close(self, path):
        account = path.account
        row = account.curve[-1]
        day = row["day"]
        if "settled" in row:
            raise ValueError(f"{day} 股息已入账")
        pending = self.pending[path.key, path.case]
        if row.get("actions"):
            for event in reversed(account.events):
                if event["day"] != day:
                    break
                if event.get("credited") and (pay := self.paydays.get((day, event["code"]))):
                    pending[pay] += verify.cents(event["credited"])
        amount = pending.pop(day, 0)
        if amount:
            remaining = verify.cents(account.receivable) - amount
            if remaining < 0:
                raise ValueError(f"{day} 已派发股息超过应收")
            account.receivable = remaining / 100
            account.cash = (verify.cents(account.cash) + amount) / 100
            row.update(settled=amount / 100, cash=account.cash, receivable=account.receivable)

    def evidence(self):
        if self.events != self.reasons.keys() or any(self.pending.values()):
            raise ValueError("存在未核对的应收或已确认但未派发的现金")
        return [[day, code, self.reasons[day, code], self.paydays.get((day, code))] for day, code in sorted(self.events)]
