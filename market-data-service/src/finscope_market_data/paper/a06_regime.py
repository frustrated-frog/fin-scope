"""Independent A06 conditional-entry research against the sealed opening strategy."""
from pathlib import Path
from statistics import fmean

from .alpha_catalysts import FrozenNews
from .alpha_daily import get, save
from .alpha_replay import historical
from .alpha_research_accounts import FILE as LIVE_FILE, CAPITAL, HALT, RISK_STOP, inputs
from .alpha_trials import START, END, SPLIT, Panel, read
from .opportunity_study import FILE as CANDIDATE_ARCHIVE, minute_rows, outcome
from .releases.manifest import verify
from .reversal_comparison import FrozenTape, Sessions, trading_hours

FILE = "a06-regime-opening-v1.json"
HOLDING = 2


def market_five(panel, day):
    i = panel.days.index(day)
    return panel.index[panel.days[i-1]]["close"] / panel.index[panel.days[i-6]]["close"] - 1


def conditional(ranks, market):
    return {day: ranked if market[day] >= 0 else [] for day, ranked in ranks.items()}


def rank_variants(ranks, archive):
    features = {(row["day"], row["code"]): row["features"] for row in archive}
    out = {}
    for label, field in (("成交额冲击优先", "amountRatio"), ("企稳幅度优先", "rebound"), ("中期趋势优先", "trend")):
        selected = {}
        for day, candidates in ranks.items():
            scored = [(features.get((day, row[0]), {}).get(field), i, row)
                      for i, row in enumerate(candidates)]
            selected[day] = [row for _, _, row in sorted(scored, key=lambda x: (
                x[0] is None, -x[0] if x[0] is not None else 0, x[1]))]
        out[label] = selected
    return out


def archived_sample(root, panel):
    source = Path(get(root / "alpha-news-source.json")["path"])
    news = FrozenNews(root, source, panel.days[panel.days.index(START) - 6], END)
    ranks, weak, _ = inputs(root, panel, news)
    ranks = ranks["rev2"]
    reference = get(root / "alpha-policy-history-v1.json")["results"]
    sessions = Sessions(root)
    raw = FrozenTape(root, sessions, panel.days[panel.days.index(START)-1], END)
    market = {day: market_five(panel, day) for day in ranks}
    filtered = conditional(ranks, market)
    comparison = []
    rankings = rank_variants(ranks, get(root / CANDIDATE_ARCHIVE, {}).get("rows", []))
    for phase, days in (("开发", [d for d in ranks if d < SPLIT]), ("原检验", [d for d in ranks if d >= SPLIT])):
        arms = []
        for label, selected in (("原 V1", ranks), ("仅过去五日非下跌时新买入", filtered), *rankings.items()):
            result = historical(panel, raw, days, selected, "rev2", CAPITAL, HOLDING, RISK_STOP,
                                weak["rev2"], halt_at=HALT)
            if label == "原 V1":
                known = next(r for r in reference["开发" if phase == "开发" else "检验"] if r["key"] == "rev2")
                if result["curve"] != known["curve"] or result["fees"] != known["fees"]:
                    raise ValueError("A06 原冻结参考在当前档案无法复现")
            arms.append(dict(label=label, timing=trading_hours(result, raw, sessions),
                             **{k: result[k] for k in ("net", "excess", "dd", "fees", "fills", "issues", "open")}))
        comparison.append(dict(phase=phase, start=days[0], end=days[-1], days=len(days),
                               eligibleDays=sum(bool(filtered[d]) for d in days), benchmark=arms[0]["net"]-arms[0]["excess"],
                               arms=arms))
    return comparison


def fresh_sample(root, panel):
    ledger = get(root / LIVE_FILE, {})
    reports = []
    with read(root, "overnight-research.db") as db:
        for day, plan in sorted(ledger.get("plans", {}).items()):
            if day <= END or day not in panel.days or not plan.get("frozen") or plan["frozen"] >= day + "T09:30":
                continue
            candidates = plan.get("candidates", {}).get("rev2", [])
            index = panel.days.index(day)
            market = market_five(panel, day)
            early, matured = [], []
            expired = index + HOLDING < len(panel.days)
            for row in candidates:
                code = row["code"]
                bars = dict((t[11:16], bar) for t, bar in minute_rows(db, code, day))
                start = bars.get("09:35")
                ten = bars.get("10:00")
                if start and ten and start["open"] > 0:
                    early.append(ten["close"] / start["open"] - 1)
                bar = panel.prices[day].get(code)
                if bar and (value := outcome(panel, index, code, bar.open, HOLDING)):
                    matured.append(value["net"])
            reports.append(dict(day=day, marketFive=market, covered=plan.get("coverage", {}).get("covered"),
                                eligible=market >= 0, n=len(candidates), priced10=len(early), expired=expired,
                                matured=len(matured), openingToTen=fmean(early) if early else None,
                                dayTwoNet=fmean(matured) if matured else None))
    return reports


def run(root, end):
    if end < END:
        raise ValueError("A06 条件研究的观察日期不能早于原检验截止日")
    verify()
    previous = get(root / FILE, {})
    historical = previous.get("historical")
    if not historical or len(historical[0]["arms"]) != 5:
        historical = archived_sample(root, Panel(root, END))
    panel = Panel(root, end)
    result = dict(asOf=end, rule="沪深300过去五日累计收益非负时允许新买入",
                  historical=historical, fresh=fresh_sample(root, panel))
    save(root / FILE, result)
    return result
