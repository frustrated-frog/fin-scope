from io import BytesIO
from zipfile import ZipFile

import numpy as np
import pytest

from finscope_market_data.long_horizon import early_prices, early_repair, early_supplement


def sample():
    days = ["2021-05-14", "2021-05-17", "2021-05-18", "2021-05-19", "2021-05-20"]
    buffer = BytesIO()
    with ZipFile(buffer, "w") as stream:
        stream.writestr("cn_data/calendars/day.txt", "\n".join(["2021-05-13", *days]))
        stream.writestr("cn_data/instruments/all.txt", "000001.SZ\t2021-05-13\t2021-05-20")
        stream.writestr("cn_data/instruments/st.txt", "000001.SZ\t2021-05-17\t2021-05-17")
        series = {"open": [10., 9.9, 10., 7., 7.], "close": [10., 10., 10., 7., np.nan],
                  "vwap": [10.] * 5, "volume": [100.25] * 5, "up_limit": [10.5] * 5, "down_limit": [9.5] * 5}
        for key, values in series.items():
            stream.writestr(f"cn_data/features/000001.SZ/{key}.day.bin",
                            np.array([1, *values], dtype="<f4").tobytes())
    bars = np.zeros((5, 1), dtype=early_prices.BAR)
    bars["volume"][0] = 10025
    bars["close"][0] = bars["opening"][0] = bars["close"][2] = 10.
    bars["exit"][3:] = True
    return days, buffer, bars


def test_repair_uses_dated_st_flags_does_not_overwrite_suspensions_exits_or_existing_quotes():
    days, buffer, bars = sample()
    with ZipFile(buffer) as package:
        extra, counts = early_supplement.additions(package, days, ["000001"], bars)
    assert counts == dict(codes=1, days=1, members={"000001": 1}, shared=1, risk=0, close=0, opening=0, protected=2)
    assert extra["volume"].tolist() == [10025] and extra["amount"].tolist() == [100250.]
    assert extra["risk"].tolist() == [1]
    assert extra["day"].astype(str).tolist() == ["2021-05-17"]
    bars[1, 0]["risk"] = True
    bars[1, 0]["previous"] = 10.
    assert early_repair.limits(extra, days, ["000001"], bars) == dict(paired=1, conflicts=0, noReference=0, risk=1)
    bars[1, 0]["risk"] = False
    assert early_repair.limits(extra, days, ["000001"], bars)["conflicts"] == 1


def test_later_roster_is_not_required_to_include_an_earlier_trading_instrument():
    days, buffer, bars = sample()
    with ZipFile(buffer) as package:
        extra, counts = early_supplement.additions(package, days, [], bars[:, :0])
    assert counts["days"] == 4 and extra["risk"].tolist() == [0, 1, 0, 0]
    raw = dict(day=np.array(["2021-05-18"], dtype="datetime64[D]"), code=np.array([1]))
    with pytest.raises(ValueError, match="重复"):
        early_repair.merge(raw, extra)
    raw["code"][0] = 2
    merged = early_repair.merge(raw, extra)
    assert merged["code"].tolist() == [1, 1, 1, 1, 2]


def test_bad_archive_or_offsets_cannot_shift_dates(tmp_path):
    days, buffer, bars = sample()
    with pytest.raises(ValueError, match="压缩包"):
        early_supplement.verified_file(tmp_path)
    with ZipFile(buffer) as package:
        with pytest.raises(ValueError, match="日历"):
            early_supplement.additions(package, days[::-1], ["000001"], bars)
        with pytest.raises(ValueError, match="长度"):
            early_supplement.column(package, "000001.SZ", "close", 0, 4, 5)
