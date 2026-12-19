"""Immutable closing observations for retrospective, full-market regime attribution."""

import json
import logging
from collections import defaultdict
from datetime import date, datetime, time
from pathlib import Path
from statistics import median
from tempfile import NamedTemporaryFile

from ..forecast.trading_calendar import previous_session
from ..research_panel import valid_bar
from .cross_enrollment import finite
from .cross_timing import Regime, environment
from .engine import SHANGHAI

LOG = logging.getLogger(__name__)
VERSION = "market-close-v1"
BAND = 0.02
SECTOR_SIZE = 10
MIN_SECTORS = 10
LEADERS = 5
TRENDS = ("上涨", "下跌", "震荡", "分化")
ROTATIONS = ("全部更替", "仍有留榜")
UNKNOWN = "资料不足"


def path(root, day):
    return root / VERSION / f"{date.fromisoformat(day)}.json"


def measure(panel, day):
    """Use the same pre-screen universe and consecutive adjusted returns as the strategy SDK."""
    members = panel.members.get(day, {})
    frame = panel.features.technical(day, list(members))
    industries = panel.facts.industries(day)
    rows, groups = {}, defaultdict(list)
    for key, daily, weekly, monthly in frame[["return_1", "momentum_5", "relative_momentum_20"]].itertuples(
        name=None
    ):
        if not valid_bar(panel.prices.get(key, {}).get(day), False):
            continue
        rows[key] = {"return_1": daily, "relative_momentum_20": monthly}
        sector = industries.get(key[3:])
        if sector and sector not in ("未知", "未分类") and finite(weekly):
            groups[sector].append(weekly)
    market = environment(panel, day, rows)
    sectors = {
        name: {"n": len(values), "move": median(values)}
        for name, values in groups.items()
        if len(values) >= SECTOR_SIZE
    }
    return {
        "day": day,
        "version": VERSION,
        "close": panel.index[day],
        "index20": market.index20,
        "breadth": market.breadth,
        "covered": market.covered,
        "universe": market.universe,
        "regime": market.regime,
        "sectors": sectors,
    }


def capture(root, panel):
    """First complete publication wins, including when two research jobs start together."""
    now = datetime.now(SHANGHAI)
    count = 0
    for day in panel.days:
        if not panel.members.get(day) or datetime.combine(date.fromisoformat(day), time(15), SHANGHAI) > now:
            continue
        dest = path(root, day)
        if dest.exists():
            continue
        data = measure(panel, day)
        if data["breadth"] is None and not data["sectors"]:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile("w", dir=dest.parent, encoding="utf-8", delete=False) as tmp:
            try:
                json.dump(
                    data | {"capturedAt": datetime.now(SHANGHAI).isoformat()},
                    tmp,
                    ensure_ascii=False,
                    allow_nan=False,
                )
                tmp.flush()
                dest.hardlink_to(tmp.name)
                count += 1
            except FileExistsError:
                continue
            finally:
                Path(tmp.name).unlink(missing_ok=True)
    return count


def archive(root, panel):
    try:
        capture(root, panel)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        LOG.warning("市场环境归档未完成，保留独立策略研究，原因 %s", type(exc).__name__)


def load(root, day, cutoff):
    file = path(root, day)
    if not file.is_file():
        return None
    try:
        row = json.loads(file.read_bytes())
        stamp = datetime.fromisoformat(row["capturedAt"])
        if (
            row["version"] != VERSION
            or row["day"] != day
            or stamp.tzinfo is None
            or stamp > cutoff
            or stamp < datetime.combine(date.fromisoformat(day), time(15), SHANGHAI)
            or not finite(row["close"])
            or row["close"] <= 0
            or type(row["universe"]) is not int
            or row["universe"] <= 0
            or type(row["covered"]) is not int
            or not 0 <= row["covered"] <= row["universe"]
            or any(row.get(k) is not None and not finite(row[k]) for k in ("index20", "breadth"))
            or (row.get("breadth") is not None and not 0 <= row["breadth"] <= 1)
            or not isinstance(row["sectors"], dict)
            or any(
                not finite(s["move"]) or type(s["n"]) is not int or s["n"] < SECTOR_SIZE
                for s in row["sectors"].values()
            )
        ):
            return None
        return row
    except (OSError, KeyError, TypeError, ValueError):
        return None


def trend(row):
    move, breadth = row.get("index20"), row.get("breadth")
    if (
        not finite(move)
        or not finite(breadth)
        or not 0 <= breadth <= 1
        or row["covered"] < 100
        or 2 * row["covered"] < row["universe"]
    ):
        return UNKNOWN
    if abs(move) <= BAND + 1e-12:
        return "震荡"
    if move > 0 and breadth > 0.5 and row.get("regime") == Regime.STRONG:
        return "上涨"
    if move < 0 and breadth < 0.5 and row.get("regime") == Regime.WEAK:
        return "下跌"
    return "分化"


def rotation(current, prior):
    missing = {"rotation": UNKNOWN}
    if not prior:
        return {**missing, "rotationReason": "缺少五个交易日前的行业截面"}
    common = current["sectors"].keys() & prior["sectors"].keys()
    missing["sectors"] = len(common)
    if len(common) < MIN_SECTORS or any(
        2 * sum(row["sectors"][name]["n"] for name in common) < row["universe"] for row in (prior, current)
    ):
        return {**missing, "rotationReason": "可比行业数或成分覆盖不足"}
    leaders = []
    for row in (prior, current):
        ordered = sorted(common, key=lambda name: (-row["sectors"][name]["move"], name))
        if row["sectors"][ordered[LEADERS - 1]]["move"] == row["sectors"][ordered[LEADERS]]["move"]:
            return {**missing, "rotationReason": "领涨行业在第五名并列"}
        leaders.append(ordered[:LEADERS])
    previous, latest = leaders
    entered = [name for name in latest if name not in previous]
    return {
        "rotation": ROTATIONS[0] if len(entered) == LEADERS else ROTATIONS[1],
        "sectors": len(common),
        "leaders": latest,
        "previousLeaders": previous,
        "entered": entered,
    }


def context(read, day, outcome):
    row = read(day)
    if not row:
        return {"trend": UNKNOWN, "rotation": UNKNOWN, "reason": "收盘环境未归档或尚不可用"}
    prior = date.fromisoformat(day)
    for _ in range(5):
        prior = previous_session(prior)
        if not prior:
            break
    earlier = read(str(prior)) if prior else None
    captured = max(datetime.fromisoformat(item["capturedAt"]) for item in (row, earlier) if item)
    result = {
        "trend": trend(row),
        "index20": row.get("index20"),
        "breadth": row.get("breadth"),
        "covered": row["covered"],
        "universe": row["universe"],
        "capturedAt": captured.isoformat(),
        "reconstructed": captured >= datetime.combine(date.fromisoformat(outcome), time(9, 30), SHANGHAI),
        **rotation(row, earlier),
    }
    if result["trend"] == UNKNOWN:
        result["trendReason"] = "指数或上涨家数缺少连续二十日资料"
    return result


if __name__ == "__main__":
    from argparse import ArgumentParser

    from ..snapshot_store import SnapshotStore
    from .cross_panel import CrossPanel

    parser = ArgumentParser(description="补建本地收盘环境，保留已有归档，不改账户或成交")
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--end", type=date.fromisoformat, required=True)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    args = parser.parse_args()
    if not 0 <= (args.end - args.start).days <= 366 or args.end > datetime.now(SHANGHAI).date():
        parser.error("仅支持截至今天的一年内区间")
    store = SnapshotStore(args.data_dir / "market-data-snapshots.db", read_only=True)
    panel = CrossPanel(args.data_dir, store, str(args.start), str(args.end))
    print("新归档交易日", capture(args.data_dir, panel))
