from types import SimpleNamespace as NS
from datetime import datetime
from finscope_market_data.paper.alpha_tape import summarize
from finscope_market_data.paper.alpha_replay import historical


def b(t, **kw):
    return NS(
        ended_at=datetime.fromisoformat("2026-09-07T" + t),
        **dict(dict(open=10, high=11, low=9, close=10, volume=2000, amount=20000), **kw),
    )


def test_no_proxy_volume_or_later_open():
    seq = [b("09:35", volume=None), b("09:40"), b("15:00", close=12)]
    assert summarize(seq) == {"2026-09-07": {"close": 12}}


def test_forward_capacity_unadjusted_lots_and_no_replacement_order():
    days = ["2026-09-04", "2026-09-07", "2026-09-08"]
    p = NS(
        days=days,
        names={},
        index={d: {"close": 100} for d in days},
        prices={d: {"000001": b("15:00", close=5)} for d in days},
    )
    tape = NS(
        close=lambda c, d: 34 if c == "600123" else 10,
        first=lambda c, d: b("09:35") if d == days[1] else None,
    )
    r = historical(
        p,
        tape,
        days[1:],
        {d: [("600123", "甲", "贵"), ("000001", "甲", "测试")] for d in days},
        "ai",
        10000,
        1,
        0.06,
    )
    assert r["fills"] == 1 and r["orders"][0]["quantity"] == 100 and r["orders"][0]["code"] == "000001"
    assert r["orders"][1]["action"] == "未成交" and r["issues"]["缺首根五分钟线"] == 1
    assert abs(sum(x["pnl"] for x in r["contributions"]) - r["net"] * 10000) < 0.01


def test_formula_skips_missing_financial_fields():
    from finscope_market_data.paper.alpha_formula import compile_score

    score = compile_score("r20 / pe if pe > 0 and orderEvent else 0")
    assert score(dict(r20=0.10, orderEvent=1, pe=None)) == 0
    assert score(dict(r20=0.10, orderEvent=None, pe=10)) == 0
    assert score(dict(r20=0.10, orderEvent=1, pe=10)) == 0.01


def test_news_cutoff_revision_and_named_subject(tmp_path):
    import sqlite3
    from finscope_market_data.paper.alpha_catalysts import NewsArchive

    path = tmp_path / "news.db"
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE news_report(id,published_at,first_seen_at,provider_code);
            CREATE TABLE news_report_version(report_id,version,title,detected_at);
            INSERT INTO news_report VALUES('a','2026-11-18T10:00','2026-11-18T11:00','CLS');
            INSERT INTO news_report_version VALUES('a',1,'甲公司：中标设备项目','2026-11-18T10:00');
            INSERT INTO news_report_version VALUES('a',2,'甲公司：未中标设备项目','2026-11-18T14:00');
        """)
    arc = NewsArchive(path, "2026-11-17", "2026-11-18")

    def query(t):
        return arc.window("2026-11-17", "2026-11-18T" + t, {"甲公司": "000001"})[0]

    assert not query("10:30")
    assert query("12:00")["000001"][0]["kind"] == "合同订单"
    assert query("14:30")["000001"][0]["kind"] == "催化撤销"


def test_coverage_does_not_treat_missing_news_as_reassurance(tmp_path):
    from finscope_market_data.paper.alpha_catalysts import NewsArchive

    events, feeds = NewsArchive(tmp_path / "absent", "2026-10-01", "2026-11-18").window(
        "2026-10-01", "2026-11-18", {}
    )
    assert not events and not feeds


def test_overlapping_raw_cache_fetches_only_missing_dates(tmp_path, monkeypatch):
    import json
    from finscope_market_data.paper.alpha_tape import RawTape

    tape = RawTape(tmp_path, "2026-11-03", "2026-11-06")
    (tape.directory / "600001-2026-11-02-2026-11-05.json").write_text(
        json.dumps({"2026-11-02": {"close": 3}, "2026-11-05": {"close": 10}})
    )
    calls = []

    def query(code, left, right):
        calls.append((str(left), str(right)))
        return {"2026-11-06": {"close": 11}}

    monkeypatch.setattr(tape, "fetch_days", query)
    assert tape.close("600001", "2026-11-05") == 10
    assert tape.close("600001", "2026-11-06") == 11
    assert tape.close("600001", "2026-11-02") is None
    assert calls == [("2026-11-06", "2026-11-06")]


def test_fixed_news_windows_remain_readable_after_source_retention(tmp_path, monkeypatch):
    from finscope_market_data.paper import alpha_catalysts as m

    original = tmp_path / "source.db"
    original.touch()
    previous = {"000001": [{"kind": "合同订单", "at": "2026-11-18T12:00", "published": "2026-11-18T10:00"}]}
    monkeypatch.setattr(
        m,
        "NewsArchive",
        lambda *args: NS(rows=[None], window=lambda *_: (previous, {"2026-11-18": {"财联社", "公告"}})),
    )
    first = m.FrozenNews(tmp_path, original, "2026-11-10", "2026-11-18")
    args = ("2026-11-10", "2026-11-18T15:00", {})
    first.window(*args)
    first.seal()
    original.unlink()
    frozen = m.FrozenNews(tmp_path, original, "2026-11-10", "2026-11-18")
    events, feeds = frozen.window(*args)
    assert frozen.archive["versions"] == 1 and events == previous and len(feeds["2026-11-18"]) == 2


def test_catalyst_requires_an_operating_benefit_for_the_named_issuer():
    from finscope_market_data.paper.alpha_catalysts import issuer_event

    for title in (
        "中标央行第三批互换便利操作100亿元",
        "全资子公司签订国有建设用地出让合同",
        "作为采购方签订设备采购合同",
        "子公司签订41.65亿元EPC总承包合同",
        "关于收到中标通知书的公告",
        "拟签订销售合同",
        "子公司入选设备项目中标候选人",
        "网传公司中标设备项目不属实",
        "第三季度建筑业新中标且签约项目21个",
        "首次公开发行股票获批上市",
    ):
        assert issuer_event(title) is None, title
    for title in ("中标1.14亿元运维服务项目", "子公司签订6.2亿元供货合同", "获得批量订单"):
        assert issuer_event(title) == "合同订单", title
    assert issuer_event("获得《药品注册证书》") == "监管批准"
    assert issuer_event("1类新药获批上市") == "监管批准"
    assert issuer_event("原设备项目中标无效") == "催化撤销"


def test_separate_revocation_blocks_prior_contract_for_the_same_issuer():
    from finscope_market_data.paper.alpha_catalysts import active_benefits

    order = {"kind": "合同订单", "published": "2026-11-23"}
    assert active_benefits([order], "2026-11-23") == [order]
    assert not active_benefits([order], "2026-11-24")
    for kind in ("催化撤销", "重大不利"):
        assert not active_benefits([order, {"kind": kind, "published": "2026-11-24"}], "2026-11-23")
