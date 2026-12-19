"""One testable lead from the development interval, never from the historical holdout."""

from . import cross_decay as decay

# Only decisions made at the signal close can affect the following opening.
RULES = {
    "buy": {
        "hypothesis": "信号日未上涨的新候选，次日入场后的弱势可能抵消选股收益。",
        "change": "只跳过信号日涨幅不大于零的新开仓，空位留现金，不递补。",
        "counterexample": "信号日回落后快速反弹，过滤会错过修复。",
    },
    "carry": {
        "hypothesis": "跌破成本后继续持有可能拖累后续收益。",
        "change": "仅对原本续持且收盘价低于持仓均价的证券，下一开盘尝试退出，不递补。",
        "counterexample": "短暂浮亏后回升，提前卖出会增加换手并错过反弹。",
    },
    "sell": {
        "hypothesis": "持仓转弱时提前发出退出信号，可能减少随后几天的损失，无法避开当晚跳空。",
        "change": "仅对原本续持且信号日下跌的证券，下一开盘尝试退出，不递补。",
        "counterexample": "下跌日后隔夜低开、日内反弹，提前卖出会锁定损失。",
    },
}
FALSIFIER = "前向共同窗口内发生规则触发和成交差异后，子版扣费净额未超过原版，则未达到预设目标。"


def period(summary, stage):
    stats = summary["stages"][stage]
    return {
        "base": summary["base"],
        "end": summary["end"],
        "days": stats["days"],
        "perUnit": stats["perUnit"],
        "mean": summary["mean"][stage],
    }


def select(left, right, change):
    """Rank by change per unit exposed. A smaller position alone cannot qualify."""
    if change["reason"]:
        return None
    candidates = []
    for stage in decay.STAGES:
        before, after = period(left, stage), period(right, stage)
        if (
            min(before["days"], after["days"]) < decay.MIN_ACTIVE
            or before["perUnit"] is None
            or after["perUnit"] is None
        ):
            continue
        unit = after["perUnit"] - before["perUnit"]
        contribution = change["delta"][stage]
        if unit < -1e-12 and contribution < -1e-12:
            candidates.append(
                {
                    "stage": stage,
                    "before": before,
                    "after": after,
                    "contributionChange": contribution,
                    "unitChange": unit,
                    "excessChange": change["delta"]["excess"],
                    **RULES[stage],
                    "metric": "NET",
                    "falsifier": FALSIFIER,
                }
            )
    return min(candidates, key=lambda row: row["unitChange"], default=None)


def split(rows):
    midpoint = len(rows) // 2
    if midpoint < decay.MIN_DAYS:
        return None
    left, right = decay.summarize(rows[:midpoint]), decay.summarize(rows[midpoint:])
    change = decay.contrast(left, right)
    if change["reason"]:
        return None
    return left, right, change, select(left, right, change)
