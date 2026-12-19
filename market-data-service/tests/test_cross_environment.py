from datetime import datetime, timedelta
from types import SimpleNamespace

import pandas as pd
import pytest

from finscope_market_data.paper import cross_environment as env

DAY = "2026-03-31"


def panel():
    keys = [f"SH:{600000 + i}" for i in range(120)]
    rows = pd.DataFrame(
        {"return_1": 0.005, "momentum_5": [i / 1000 for i in range(120)], "relative_momentum_20": 0.1}, index=keys
    )
    dates = [str(ts.date()) for ts in pd.bdate_range(end=DAY, periods=21)]
    return SimpleNamespace(
        members={DAY: dict.fromkeys(keys)},
        features=SimpleNamespace(technical=lambda *_: rows),
        facts=SimpleNamespace(industries=lambda d: {c[3:]: str(i // 10) for i, c in enumerate(keys)}),
        prices={k: {DAY: (100.0, 101.0, "QFQ", 120)} for k in keys},
        days=[DAY],
        index={d: 100 + i for i, d in enumerate(dates)},
    )


def test_capture_pins_full_pre_screen_observations(tmp_path):
    market = panel()
    assert env.capture(tmp_path, market) == 1
    market.index[DAY] = 60
    assert env.capture(tmp_path, market) == 0
    now = datetime.now(env.SHANGHAI)
    row = env.load(tmp_path, DAY, now)
    assert row["close"] == 120 and row["covered"] == 120 and row["breadth"] == 1
    assert row["sectors"]["1"]["n"] == 10
    assert env.trend(row) == "上涨"
    assert env.load(tmp_path, DAY, datetime.fromisoformat(row["capturedAt"]) - timedelta(seconds=1)) is None
    env.path(tmp_path, DAY).write_text("[]")
    assert env.load(tmp_path, DAY, now) is None


@pytest.mark.parametrize(
    "move,breadth,expected",
    [
        (0.025, 0.6, "上涨"),
        (-0.025, 0.4, "下跌"),
        (0.02, 0.6, "震荡"),
        (-0.02, 0.2, "震荡"),
        (0.05, 0.4, "分化"),
        (-0.1, 0.6, "分化"),
        (0.05, None, env.UNKNOWN),
    ],
)
def test_sideways_band_is_inclusive_and_disagreement_is_not_a_trend(move, breadth, expected):
    label = "偏强" if move > 0 and (breadth or 0) > 0.5 else "偏弱" if move < 0 and breadth < 0.5 else "分化"
    row = {"regime": label, "index20": move, "breadth": breadth, "covered": 100, "universe": 200}
    assert env.trend(row) == expected
    assert env.trend(dict(row, universe=201)) == env.UNKNOWN


def test_rotation_requires_dated_common_members_and_a_unique_cut():
    now = env.measure(panel(), DAY) | {"capturedAt": "2026-04-01T09:30:00+08:00"}
    older = env.measure(panel(), DAY) | {"capturedAt": "2026-03-24T15:00:00+08:00"}
    for rec in older["sectors"].values():
        rec["move"] *= -1
    rows = {DAY: now, "2026-03-24": older}
    result = env.context(rows.get, DAY, "2026-04-01")
    assert result["rotation"] == "全部更替" and result["reconstructed"]
    assert env.rotation(now, now)["rotation"] == "仍有留榜"
    assert env.rotation(now, dict(older, universe=241))["rotation"] == env.UNKNOWN
    older["sectors"]["4"]["move"] = older["sectors"]["5"]["move"]
    assert "并列" in env.rotation(now, older)["rotationReason"]
    missing = env.context({DAY: now}.get, DAY, "2026-04-01")
    assert missing["trend"] == "上涨" and missing["rotation"] == env.UNKNOWN
