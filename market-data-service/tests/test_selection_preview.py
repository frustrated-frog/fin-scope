from datetime import datetime
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from finscope_market_data.paper.selection_preview import SelectionPreview, preview


def bar(stamp, close, pb, industry, roe):
    return SimpleNamespace(observed_at=datetime.fromisoformat(stamp), close=close, amount=1000.,
                           researchFacts=dict(industry=industry, valuation=dict(pb=pb), filing=dict(roe=roe)))


def test_filter_pair_and_budget_use_only_selected_clock_and_independent_seats():
    at = "2026-09-18T14:45:00+08:00"
    panel = {"000001": [bar(at, 10, 1, "金融", .05)], "688001": [bar(at, 100, 1.4, "金融", .12)],
             "000002": [bar(at, 12, None, "机械", .06)],
             "000003": [bar("2026-09-19T15:00:00+08:00", 11, 1.2, "金融", .1)]}
    spec = SelectionPreview(filters=[dict(field="pb", minimum=0)],
                            pair=dict(rank_by="roe", tails=2, same_industry=True,
                                      gaps=[dict(field="pb", relative=True, maximum=.5)]), slots=1)
    small = preview(panel, spec, 20000)
    today, later = small["days"]
    assert today["filters"] == [dict(field="pb", missing=1, remaining=2)]
    assert [s["edges"] for s in today["pairing"]["stages"]] == [1,1,1,0]
    assert today["shares"]["688001"] == 0 and not small["daysWithPairs"] and later["quoted"] == 0
    large = preview(panel, spec, 20100)
    pair, = large["days"][0]["pairing"]["pairs"]
    assert pair["low"] == "000001" and pair["highShares"] == 200 and large["daysWithPairs"] == 1
    with pytest.raises(ValidationError):
        SelectionPreview(filters=[dict(field="roe", minimum=1, maximum=0)])


@pytest.mark.asyncio
async def test_gateway_preview_persists_full_interval_summary_when_requesting_one_page(tmp_path):
    import gzip
    import json
    from finscope_market_data.paper.gateway import development_tools
    from finscope_market_data.paper.lab import PaperLab

    dataset = tmp_path / "dev.gz"
    rows = [dict(at=f"2026-10-{day}T14:45:00+08:00", close=10., amount=500., researchFacts={"filing":{"roe":roe}})
            for day, roe in [(12,0.),(13,.1)]]
    with gzip.open(dataset, "wt") as stream:
        json.dump({"600001":rows}, stream)
    config = tmp_path / "research.json"
    config.write_text(json.dumps(dict(capital=20000, developmentFile=str(dataset))))
    await development_tools(config).call_tool("preview_selection", dict(
        spec=dict(filters=[dict(field="roe", minimum=0, include_minimum=False)]), limit=1))
    compact = json.loads(config.with_name("selection-preview.json").read_text())
    assert compact["sessions"] == 2 and compact["last"] == "2026-10-13"
    assert compact["stages"][1] == dict(label="ROE>0%", days=1)
    lab = PaperLab(tmp_path / "paper.db", lambda: None)
    job = lab.jobs.submit(dict(origin="选股试算"))["jobId"]
    lab.jobs.save_selection_preview(job, compact, "候选 1 开发试算")
    assert lab.jobs.list()[0]["selectionPreview"] == {**compact, "source":"候选 1 开发试算"}
