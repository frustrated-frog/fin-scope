"""Issuer event identity, publication-time profitability scenarios and sector-relative repricing."""

from collections import defaultdict
from datetime import date
from difflib import SequenceMatcher
from hashlib import sha256
from pathlib import Path
from statistics import fmean, median
import re
from .alpha_daily import get, save


def normalized(text):
    return re.sub(r"[^\w\u4e00-\u9fff]", "", text).lower()


def identity(events):
    """Conservative same-company matching; preserve separate awards with different project titles."""
    result = []
    buckets = defaultdict(list)
    for e in sorted(events, key=lambda r: (r["at"], r["id"])):
        rows = buckets[e["code"], e["kind"]]
        t = normalized(e["title"]).removeprefix(normalized(e["name"]))
        matches = []
        for g in reversed(rows):
            prev = g["first"]
            delta = date.fromisoformat(e["at"][:10]) - date.fromisoformat(
                prev["at"][:10]
            )
            old = g["titleKey"]
            text = e.get("excerpt") or ""
            other = prev.get("excerpt") or ""
            quoted = lambda v: {
                normalized(t)
                for t in re.findall(r"[“《]([^”》]{9,80})[”》]", v)
                if re.search("项目|工程|标段|采购|注册证", t)
            }
            amounts = lambda v: set(
                re.findall(r"[0-9]+(?:\.[0-9]+)?(?:亿元|万元|万美元)", v)
            )
            shared = SequenceMatcher(None, t, old, autojunk=False).find_longest_match()
            wording = t[shared.a : shared.a + shared.size]
            a, b = normalized(text), normalized(other)
            same_project = any(q in b for q in quoted(text)) or any(
                q in a for q in quoted(other)
            )
            common = SequenceMatcher(
                None, a[:450], b[:450], autojunk=False
            ).find_longest_match()
            passage = a[common.a : common.a + common.size]
            named_contract = common.size >= 17 and re.search(
                "装修工程|标准化产线|标段|工业园区|改扩建工程|采购项目", passage
            )
            precise = (
                same_project
                or (
                    delta.days <= 7
                    and named_contract
                    and bool(amounts(text) & amounts(other))
                )
                or (
                    shared.size >= 9
                    and bool(amounts(text) & amounts(other))
                    and re.search("医院|光学|设备|铁路|工程|标段|产线|园区", wording)
                )
            )
            if precise and delta.days <= 120:
                matches.append(g)
                break
            if delta.days > 7:
                continue
            if e["id"] == prev["id"] or (
                len(t) >= 9
                and old == t
                and "关于项目中标" not in t
                and "关于收到中标" not in t
            ):
                matches.append(g)
                break
            if (
                min(len(t), len(old)) < 14
                or not prev.get("excerpt")
                or not e.get("excerpt")
            ):
                continue
            prefix = t.startswith(old) or old.startswith(t)
            a = normalized(prev["excerpt"])
            b = normalized(e["excerpt"])
            # A lookalike headline alone is insufficient to merge distinct contracts.
            if (
                prefix or SequenceMatcher(None, t, old).ratio() > 0.68
            ) and SequenceMatcher(
                None, a[:320], b[:320], autojunk=False
            ).ratio() > 0.70:
                matches.append(g)
                break
        if matches:
            g = matches[0]
        else:
            g = dict(
                key=sha256(
                    (e["code"] + "|" + e["id"] + "|" + e["at"]).encode()
                ).hexdigest()[:16],
                first=e,
                titleKey=t,
                reports=[],
            )
            rows.append(g)
            result.append(g)
        g["reports"].append(
            {k: e.get(k) for k in ("id", "at", "url", "source", "title")}
        )
    return result


def impact(e, reports, cutoff):
    cut = cutoff if "T" in cutoff else cutoff + "T15:00:00"
    years = sorted(
        (r for r in reports if r["available"] <= cut),
        key=lambda r: r["year"],
        reverse=True,
    )[:3]
    last = years[0] if years else {}
    profits = [r["profit"] for r in years if r.get("profit") is not None]
    margin = (
        last["profit"] / last["sales"]
        if last.get("sales") and last["sales"] > 0 and last.get("profit") is not None
        else None
    )
    normal = median(profits) if len(profits) >= 2 else None
    text = e["title"] + " " + (e.get("excerpt") or "")
    amt = e.get("orderAmount")
    foreign = bool(re.search("美元|欧元|港元|迪拉姆|印尼盾|日元", text))
    if foreign:
        amt = None
    if amt is None and not foreign and e["kind"] == "合同订单":
        m = re.search(
            r"(?:中标价|中标|合同金额|签订|订单总额|中标金额)(?:约|合计|为|人民币|：|:|共|总额|总计|金额|达|\s){0,8}([0-9.]+)(亿元|万元)",
            text,
        )
        if m:
            amt = float(m[1]) * (1e8 if m[2] == "亿元" else 1e4)
    seller = 1.0 if "联合体" not in text and "联合中标" not in text else None
    subsidiary = bool(re.search("子公司|孙公司|参股企业|控股企业", text))
    full = bool(re.search("(?<!非)全资(?:子|孙)公司", text))
    equity = 1.0 if not subsidiary or full else None
    share = re.search(
        r"(?:本公司|公司|子公司)(?:承担|承接|所占|占联合体)(?:的)?(?:合同)?(?:份额|比例)(?:约为|为|约|：)?\s*([\d.]+)%",
        text,
    )
    if share:
        seller = float(share[1]) / 100
    term = re.search(
        r"(?:工期|履约期限|履行期限|合同期限|服务期限|供货期)(?:共计|暂定|约为|为|约|：|:|\s)*([\d.]+)\s*(个月|月|年|日历天|天)",
        text,
    )
    years_term = (
        float(term[1])
        * {"年": 1, "月": 1 / 12, "个月": 1 / 12, "日历天": 1 / 365, "天": 1 / 365}[
            term[2]
        ]
        if term
        else None
    )
    gross = last.get("grossMargin")
    projected = (
        amt * seller * equity * margin
        if amt
        and seller is not None
        and equity is not None
        and margin is not None
        and e["kind"] == "合同订单"
        else None
    )
    normalized_profit = (
        projected / max(1, years_term)
        if projected is not None and years_term and years_term > 0
        else None
    )
    annual_impact = (
        normalized_profit / normal
        if normalized_profit is not None and normal and normal > 0
        else None
    )
    return dict(
        annualRevenue=last.get("sales") or e.get("annualRevenue"),
        normalProfit=normal,
        years=len(profits),
        period=last.get("year"),
        available=last.get("available"),
        grossMargin=gross,
        netMargin=margin,
        orderAmount=amt,
        contractShare=seller if e["kind"] == "合同订单" else None,
        ownerShare=equity if e["kind"] == "合同订单" else None,
        termYears=years_term,
        projectedProfit=projected,
        annualImpact=annual_impact,
        scale=amt / last["sales"]
        if amt and last.get("sales") and last["sales"] > 0
        else None,
        reason=(
            "监管批准或其他披露未给出可归属订单，不估算新增利润"
            if e["kind"] != "合同订单"
            else "币种或折算未核实"
            if foreign
            else "缺合同金额"
            if not amt
            else "联合体份额或归属比例未知"
            if None in (equity, seller)
            else "缺当时可用财报"
            if margin is None
            else "缺明确履约期，保留总额情景"
            if not years_term
            else "缺正的正常年度利润基数"
            if annual_impact is None
            else "按历史净利率、均匀履约的情景；未验证项目毛利和回款"
        ),
    )


def build(root):
    from .alpha_trials import Panel, END
    from ..research_fundamentals import FinancialHistory

    panel = Panel(root, END)
    finance = get(root / "event-annual-reports.json", {})
    hist = FinancialHistory(root, panel.days[0], END)
    members = {}

    def sector_move(code, start, end):
        if not start or not end or start >= end:
            return (0.0, 0.0) if start == end and start else (None, None)
        if start not in members:
            members[start] = hist.industries(start)
        sector = members[start].get(code)
        prices = panel.prices
        others = [
            prices[end][c].close / prices[start][c].close - 1
            for c, s in members[start].items()
            if sector
            and s == sector
            and c != code
            and c in prices[start]
            and c in prices[end]
        ]
        return panel.index[end]["close"] / panel.index[start]["close"] - 1, fmean(
            others
        ) if len(others) >= 4 else None

    rows = []
    events = get(root / "alpha-event-population.json")["items"]
    by_report = {(r["id"], r["at"]): r for r in events}
    for g in identity(events):
        e = g["first"]
        calc = impact(e, finance.get(e["code"], []), e["pricedThrough"])
        market, sector = sector_move(e["code"], e["beforeEvent"], e["pricedThrough"])
        updates = []
        for ref in g["reports"][1:]:
            later = by_report[ref["id"], ref["at"]]
            later_impact = impact(
                later, finance.get(e["code"], []), later["pricedThrough"]
            )
            if later_impact != (updates[-1]["impact"] if updates else calc):
                updates.append(
                    dict(at=later["at"], title=later["title"], impact=later_impact)
                )
        rows.append(
            dict(
                **{k: v for k, v in e.items() if k != "excerpt"},
                economicKey=g["key"],
                impact=calc,
                reports=g["reports"],
                updates=updates,
                marketMove=market,
                sectorMove=sector,
                abnormal=e["sinceEvent"] - sector
                if e["sinceEvent"] is not None and sector is not None
                else None,
            )
        )
    save(
        root / "event-economic-cases.json",
        dict(items=rows, publications=sum(len(r["reports"]) for r in rows)),
    )
    print(
        "经济事件",
        len(rows),
        "有金额",
        sum(r["impact"]["orderAmount"] is not None for r in rows),
        "有归属利润情景",
        sum(r["impact"]["projectedProfit"] is not None for r in rows),
        flush=True,
    )


if __name__ == "__main__":
    build(Path("data"))
