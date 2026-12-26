from datetime import datetime
from types import SimpleNamespace

import pytest

from finscope_market_data.long_horizon import archive, desk, protocol, results, style_funds as style
from finscope_market_data.paper import cross_experiment_archive as sealed


def study():
    return dict(version=protocol.VERSION, dates=["2024-12-31", "2025-01-02", "2025-01-27", "2025-02-05"],
                passive=[200., 210., 210., 189.], periods={"full": dict(offset=0, until=3)},
                strategies=[dict(key="any", equity=[100., 105., 110., 100.])])


def test_identical_dates_and_ex_dividend_reference_compounding(tmp_path, monkeypatch):
    data = study()
    packages = {day: day.encode() for day in data["dates"]}
    hashes = {day: archive.fingerprint(content) for day, content in packages.items()}
    report = dict(study=data, evidence={"sources": {"packages": hashes}})
    monkeypatch.setattr(archive, "read_package", lambda path: str(datetime.strptime(path.stem, "%Y%m%d").date()).encode())

    def parse(raw, day):
        i = data["dates"].index(str(day))
        assert raw == str(day).encode()
        return [SimpleNamespace(symbol=SimpleNamespace(code=k, market=SimpleNamespace(value="SH")),
                                volume=100, close=[100., 105., 100., 90.][i],
                                previous_close=100.) for k in (style.CONTROL, *style.FUNDS)]

    monkeypatch.setattr(style.TdxDailyPackageService, "parse_style_references", parse)
    nav = style.series(tmp_path, report)
    assert set(nav) == set(style.FUNDS)
    assert nav["510880"] == pytest.approx([1, 1.05, 1.05, .945])
    data["passive"][-1] = 200.
    with pytest.raises(ValueError, match="510300"):
        style.series(tmp_path, report)
    monkeypatch.setattr(style.TdxDailyPackageService, "parse_style_references", lambda *_: [])
    with pytest.raises(ValueError, match="对照缺失"):
        style.series(tmp_path, report)
    hashes["2024-12-31"] = "changed"
    with pytest.raises(ValueError, match="不属于"):
        style.series(tmp_path, report)


def test_full_period_and_complete_months_use_same_opening_and_do_not_mix():
    nav = {code: [1., .95, .99, 1.05] for code in style.FUNDS}
    period = style.evaluate(study(), nav)["periods"]["full"]
    assert period["completeThrough"] == "2025-01-27"
    fund = period["funds"]["510880"]
    assert fund["net"] == pytest.approx(.05)
    assert fund["completeNet"] == pytest.approx(-.01)
    pair = fund["comparisons"]["any"]
    assert pair["months"] == pair["wins"] == 1
    assert pair["gap"] == pytest.approx(-.05) and pair["average"] == pytest.approx(.11)
    assert style.compare([1., 1.], [1., 2.], 0, 1, [0])["correlation"] is None


def test_optional_style_file_must_match_primary_record(tmp_path):
    data = study()
    data["dates"][0] = protocol.FIRST_SIGNAL
    data["dates"][-1] = str(protocol.END)
    data["coverage"] = dict(inputDigest=archive.fingerprint(archive.canonical({})))
    base = results.save(tmp_path, protocol.END, data, {}, {})
    path = style.location(tmp_path, protocol.END)
    nav = {code: [1., .95, .99, 1.05] for code in style.FUNDS}
    sealed.publish(path, style.identity(base), datetime.now(archive.ZONE), style.evaluate(data, nav))
    view = desk.report(tmp_path / "paper.db")
    assert view["styleFunds"]["originalDigest"] == base["digest"]
    with pytest.raises(ValueError, match="不符"):
        style.read(tmp_path, protocol.END, {"digest": "earlier"})
    path.write_text("broken")
    view = desk.report(tmp_path / "paper.db")
    assert "styleFunds" not in view and view["styleError"] and view["status"] == "READY"
