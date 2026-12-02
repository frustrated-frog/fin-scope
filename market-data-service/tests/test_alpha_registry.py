from finscope_market_data.paper.alpha_mechanisms import POLICIES
from datetime import datetime
from finscope_market_data.paper import alpha_registry as r
from finscope_market_data.paper import alpha_research_accounts as live
from finscope_market_data.paper.alpha_daily import save


def test_registration_preserves_frozen_version_and_separate_accounts(tmp_path):
    root = tmp_path
    (root / "alpha-daily").mkdir()
    proposal = dict(date=r.ORIGINAL, results={}, spec=dict(title="A03 测试", rationale="测试", formula="r1", days=20, stop=6))
    save(root / "alpha-daily" / (r.ORIGINAL + ".json"), proposal)
    save(root / "alpha-quality.json", dict(results={}))
    save(root / "alpha-mechanisms.json", dict(methods=POLICIES, results={}))
    live.enroll(root, datetime(2026, 12, 2))
    for _ in range(2):
        r.bootstrap(root)
    proposal["spec"]["formula"] = "r5"
    r.write_versions(root, [r.daily_version(proposal)])
    data = r.snapshot(root)
    assert [v["id"] for v in data["versions"]] == list(r.FAMILIES)
    assert data["versions"][0]["rule"] == "r1"
    assert [a["id"] for a in data["accounts"]] == ["A06/rev2","A07/event"]
    assert all(not a["curve"] and a["cash"] == a["equity"] == 10000 for a in data["accounts"])
    proposal.update(date="2026-12-04", enabled="2026-12-04")
    save(root / "alpha-daily/2026-12-04.json", proposal)
    r.write_versions(root, [r.daily_version(proposal)])
    data = r.snapshot(root)
    assert data["versions"][-1]["accounts"] == ["AI-2026-12-04/ai", "AI-2026-12-04/hold"]
    assert data["accounts"][-1]["first"] == "2026-12-07"
