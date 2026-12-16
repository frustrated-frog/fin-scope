"""Explain differences between two settled books. Never value a hypothetical fill."""
from collections import defaultdict
from datetime import date

from ..forecast.trading_calendar import previous_session
from .engine import money


def executions(points):
    signed = defaultdict(int)
    for p in points:
        for e in p["events"]:
            if e["action"] == "成交":
                signed[p["at"][:10], e["code"]] += e["quantity"] * (1 if e["side"] == "BUY" else -1)
    return signed


def mark_repeats(points):
    """Annotate the read projection before dropping the session just outside the window."""
    skipped = set()
    for p in points:
        for decision in p.get("lotDecisions", []):
            day, code, side = decision["day"], decision["code"], decision["side"]
            previous = str(previous_session(date.fromisoformat(day)))
            decision["repeated"] = (previous, code, side) in skipped
            if decision["retained"]:
                skipped.add((day, code, side))


def decisions(points, other):
    main, base = executions(points), executions(other)
    rows = []
    for p in points:
        for decision in p.get("lotDecisions", []):
            key = decision["day"], decision["code"]
            rows.append(dict(decision, filled=main[key], controlFilled=base[key]))
    return rows


def compare(result, main, control, points, other, levels, base):
    """Window P&L removes any pre-existing equity gap, including on day 21 and later."""
    legs = result["main"], result["control"]
    by_code = defaultdict(float)
    for sign, leg in zip((1, -1), legs):
        if "total" not in leg["costs"]:
            raise ValueError(leg["costs"]["reason"])
        for item in leg.pop("stocks"):
            by_code[item["code"]] += sign * (item["net"] + item["fees"])
    a, b = legs
    net = money(a["pnl"] - b["pnl"])
    saved = money(b["fees"] - a["fees"])
    stocks = [{"code": c, "amount": money(v)} for c, v in sorted(by_code.items()) if money(v)]
    stocks.sort(key=lambda s: -abs(s["amount"]))
    receivable = money(a["receivable"] - b["receivable"])
    residual = money(net - saved - sum(s["amount"] for s in stocks) - receivable)
    series = [[p["at"][:10], p["equity"] / a["opening"] - 1, q["equity"] / b["opening"] - 1,
               levels[p["at"][:10]] / levels[base] - 1] for p, q in zip(main, control)]
    rows = decisions(points, other)
    skipped = [d for d in rows if d["retained"]]
    return {"series": series, "decisions": rows, "reviewed": len(rows), "retained": len(skipped),
            "repeated": sum(d["repeated"] for d in rows), "different": sum(k["different"] for k in result["blocks"]),
            "fills": a["fills"] - b["fills"], "turnover": money(a["amount"] - b["amount"]),
            "exposure": a["exposure"] - b["exposure"], "drawdown": a["drawdown"] - b["drawdown"],
            "net": net, "saved": saved, "other": money(net - saved), "stocks": stocks, "receivable": receivable,
            "residual": residual, "openingGap": money(a["opening"] - b["opening"]),
            "endingGap": money(a["equity"] - b["equity"])}


def interpretation(result, window):
    effect = result["experiment"]
    if not effect["retained"]:
        return "尚未略过调仓，无法评估成本规则"
    if result["days"] < window:
        return f"等待满 {window} 个共同收盘日，当前仅展示实际差额"
    if not all(p["different"] for p in result["blocks"]):
        return "至少一段收盘持仓完全相同，继续观察"
    if effect["net"] <= 0 or effect["drawdown"] > 0:
        return "本窗口未同时满足扣费盈亏改善和最大回撤不扩大"
    return "本窗口扣费盈亏改善且回撤未扩大，需继续验证"
