"""Independent signal, entry and exit policies. All bars supplied to a decision are completed."""
from datetime import datetime, timedelta


def score(f):
    # Prefer stabilization, sector breadth and moderate volatility; penalize rebound already realized.
    return (f["breadth"] + min(0.12, max(0, -f["shock"])) * 3
            - f["risk"] * 8 - max(0, f["rebound"] - .025) * 6
            + (.10 if (f["roe"] or 0) > 0 else 0))


def entry(mode, previous, observed, at, published=None):
    """The result authorizes only the NEXT five-minute bar, never the observed bar's open."""
    if not observed or previous <= 0:
        return False
    if published and observed[0][0] <= published:
        return False
    first, last = observed[0][1], observed[-1][1]
    if first["open"] > previous * 1.035:
        return False
    if mode == "pullback":
        return last["low"] <= previous * .995 and last["close"] >= previous * .995
    if mode == "confirmation":
        return len(observed) >= 2 and last["close"] > first["high"] and last["close"] > last["open"]
    if mode == "event":
        return bool(published and at > published and last["close"] > last["open"] and last["close"] < previous * 1.08)
    raise ValueError("未知入场规则")


def available_after(a, b):
    return datetime.fromisoformat(b) - datetime.fromisoformat(a) == timedelta(minutes=5)


def exit_reason(family, age, gain, invalid=False):
    if invalid:
        return "事件撤销或投资条件失效"
    if gain <= -.06:
        return "达到止损线"
    if family == "A06" and gain >= .045:
        return "反弹达到兑现条件"
    if family == "A07" and gain >= .08:
        return "事件涨幅达到兑现条件"
    if age >= (3 if family == "A06" else 5):
        return "机会到期"
    return None
