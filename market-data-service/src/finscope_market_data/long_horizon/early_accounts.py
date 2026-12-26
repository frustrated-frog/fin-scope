"""Additional execution rules for older ChiNext orders and the sparse historical quotes."""
from decimal import Decimal

from ..paper.engine import money
from . import ledger, quality_accounts, verify

REFORM = "2020-08-24"


def old_board_limit(day, order, bar):
    if (day >= REFORM or not order.code.startswith("30") or not order.quantity
            or bar["opening"] <= 0 or bar["previous"] <= 0 or (order.buy and (bar["risk"] or bar["exit"]))):
        return False
    width = Decimal(".05" if bar["risk"] or bar["exit"] else ".10")
    reference = Decimal(str(bar["previous"]))
    if order.buy:
        return bar["opening"] >= money(reference * (1 + width))
    return bar["opening"] <= money(reference * (1 - width))


class EarlyAccount(ledger.Account):
    def _execute(self, today, order, bar, previous_volume, stats, changes):
        if order.signal >= today:
            raise ValueError("早期交易日期未晚于收盘信号")
        if not old_board_limit(today, order, bar):
            return super()._execute(today, order, bar, previous_volume, stats, changes)
        stats["requested"] += 1
        stats["rejected"] += 1
        stats["LIMIT"] += 1
        if self.audit:
            self.events.append(dict(day=today, code=order.code, kind="BUY" if order.buy else "SELL",
                                    signal=order.signal, planned=order.quantity, filled=0, price=0.,
                                    opening=float(bar["opening"]), fee=0., gross=0., reason="LIMIT"))

    def _mark(self, today, code, pos, bar, stats):
        # Here suspensions can be missing rows. Never make them tradable or infer an exit after 20 days.
        if bar["close"] <= 0 and not bar["exit"] and pos.mark > 0:
            pos.absent += 1
            pos.missing += 1
            stats["stale"] += 1
            stats["longGaps"] += int(pos.missing >= 20)
            return pos.quantity * pos.mark
        if bar["exit"]:
            pos.exiting = True
        return super()._mark(today, code, pos, bar, stats)


def check_prices(path, tape, days, columns):
    """Use integer ticks to independently reject any adverse limit fill, regardless of order type."""
    count = 0
    for event in path["orders"]:
        if not event.get("filled"):
            continue
        code, day = event["code"], event["day"]
        bar = tape.bars[days[day], columns[code]]
        wider = code.startswith(("688", "689")) or (code.startswith("30") and day >= REFORM)
        narrow = (bar["risk"] or bar["exit"]) and day < "2026-07-06"
        percent = 20 if wider else (5 if narrow else 10)
        sign = 1 if event["kind"] == "BUY" else -1
        tick = verify.cents(bar["previous"])
        boundary = (tick * (100 + sign * percent) + 50) // 100
        verify.require(tick > 0 and sign * (verify.cents(event["opening"]) - boundary) < 0,
                       f"{day} {code} 成交触及不利价限")
        count += 1
    return count


def launch(tape, samples, columns, start, end, rules, *, account_type=EarlyAccount):
    accounts, proof, checks = quality_accounts.launch(
        tape, samples, columns, start, end, rules=rules, account_type=account_type)
    days = {d: i for i, d in enumerate(tape.days)}
    checks["priceChecks"] = sum(check_prices(path, tape, days, columns)
                                for group in proof.values() for path in group.values())
    verify.require(checks["priceChecks"] == checks["fills"], "历史成交价限检查遗漏")
    return accounts, proof, checks
