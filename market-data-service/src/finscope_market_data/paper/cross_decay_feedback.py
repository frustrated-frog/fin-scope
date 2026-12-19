"""Bounded hypotheses from two chronological halves of one prior development ledger."""

from . import cross_decay as decay
from . import cross_diagnosis
from . import cross_position_ledger as ledger
from .cross_decay_evidence import sensitivity
from .cross_research_feedback import observation
from .engine import SHANGHAI

LABELS = {
    "cash": "前收未投资",
    "timing": "开盘仓位变动",
    "buy": "买入至收盘",
    "carry": "续持",
    "sell": "卖出前隔夜",
    "fees": "税费",
    "slippage": "滑点",
}


def describe(rows, a, b, change):
    midpoint = len(rows) // 2
    left, right = rows[:midpoint], rows[midpoint:]
    delta = change["delta"]
    parts = "、".join(f"{title} {delta[key] * 10000:+.2f}" for key, title in LABELS.items())
    limits = sensitivity(left, right)
    return (
        f"开发段按收益日顺序等分，分界收盘 {a['end']}，保留连续持仓。"
        f"前后 {a['days']} / {b['days']} 日，持仓或成交 {a['active']} / {b['active']} 日。"
        f"日均扣费超额相对沪深 300 为 {a['mean']['excess'] * 10000:+.2f} / {b['mean']['excess'] * 10000:+.2f} 基点，"
        f"后减前 {delta['excess'] * 10000:+.2f} 基点。分项变化（基点/日）为{parts}。"
        f"两半各剔除连续 {limits['days']} 个收益日后，差值范围 "
        f"{limits['lower']['delta'] * 10000:+.2f} 至 {limits['upper']['delta'] * 10000:+.2f} 基点。"
        "个股项对比相同持有时段的指数，混有行业和风格影响。仅用于提出可证伪的假设。"
    )


def development(store, job, family, sample, capital, cutoff, unavailable, *, signal, source):
    """Accept a single development sample. Never request a second phase, stock history or environment labels."""
    try:
        if (
            not getattr(store, "path", None)
            or not signal
            or cutoff.tzinfo is None
            or sample["end"] >= cutoff.astimezone(SHANGHAI).date().isoformat()
            or sample["days"] <= 2 * decay.MIN_DAYS
        ):
            return []
        root = store.path.parent
        if sample.get("positionLedger") is None:
            archive = ledger.archive_path(root, job, family, "development", sample)
            if archive.stat().st_mtime > cutoff.timestamp():
                return []
        info = {"job": job, "family": family, "capital": capital}
        rows, _, _ = decay.verified(root, store, info, "development", sample, unavailable, cutoff, signal=signal)
        split = cross_diagnosis.split(rows)
        if not split:
            return []
        a, b, change, lead = split
        detail = describe(rows, a, b, change)
    except (*decay.DATA_ERRORS, ValueError):
        return []
    record = observation(job, source + "开发段分期", sample, detail)
    if lead:
        record["diagnosis"] = lead
    return [record]
