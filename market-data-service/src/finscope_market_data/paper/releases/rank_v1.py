"""Version 1 executable policy."""
import hashlib
from statistics import fmean
from .formula_v1 import compile_score


def candidates(panel, day, key, spec):
    if key == "quality":
        for _, c, sector, note in panel.quality[day]:
            yield c, sector, panel.prices[day].get(c), note
        return
    if key.isdigit():
        for code, (gap, sector, bar) in sorted(panel.events[day].items(), key=lambda x: (-x[1][0], x[0])):
            yield code, sector, bar, f"利润同比增长，跳空 {gap:.1%} 强于行业和指数，首 15 分钟收涨"
        return
    groups = panel.groups[day]
    ranked = []
    if key == "ai":
        from ..alpha_inputs import ResearchInputs, EXTRA

        evaluate = compile_score(spec["formula"])
        extended = evaluate.fields & EXTRA
        if extended and not hasattr(panel, "research_inputs"):
            panel.research_inputs = ResearchInputs(panel)
        i = panel.days.index(day)
        session_index = i
        market = panel.index[panel.days[i - 1]]["close"] / panel.index[panel.days[i - 6]]["close"] - 1
        history = [panel.prices[d] for d in panel.days[i - 21 : i]]
    for i, (mean, sector, strong, rows) in enumerate(groups):
        if key not in ("hold", "ai") and (not strong or i >= (len(groups) + 4) // 5):
            continue
        breadth = fmean(x[1] > 0 for x in rows)
        if key == "ai" and extended:
            sector20 = fmean(x[4] for x in rows)
            sector1 = fmean(x[2] for x in rows)
        for c, r5, r1, vol, r20 in rows:
            if key == "catch" and not (r5 < mean and r1 > 0 and vol > 1):
                continue
            note = f"行业 5 日 {mean:+.1%}，个股 {r5:+.1%}，成交额 {vol:.1f} 倍"
            if key == "ai":
                bars = [h[c] for h in history]
                returns = [b.close / a.close - 1 for a, b in zip(bars, bars[1:])]
                risk = max(0, fmean(r * r for r in returns) - fmean(returns) ** 2) ** 0.5
                lo, hi = min(b.low for b in bars[1:]), max(b.high for b in bars[1:])
                other = {}
                if extended:
                    other = panel.research_inputs.values(panel, session_index, c)
                    other.update(
                        sector20=sector20,
                        excess1=r1 - sector1,
                        market20=panel.index[panel.days[session_index - 1]]["close"]
                        / panel.index[panel.days[session_index - 21]]["close"]
                        - 1,
                    )
                score = evaluate(
                    dict(
                        **other,
                        r1=r1,
                        r5=r5,
                        r20=r20,
                        industry=mean,
                        breadth=breadth,
                        market=market,
                        vol=vol,
                        risk=risk,
                        location=(bars[-1].close - lo) / (hi - lo) if hi > lo else 0.5,
                    )
                )
                if score <= 0:
                    continue
                rank = (0, -score)
                note += f"，模型分 {score:.3f}"
            elif key in ("hold", "peer"):
                rank = (0 if key == "hold" else i, hashlib.sha256(c.encode()).digest())
            else:
                rank = (i, r5 if key == "catch" else -r5)
            ranked.append((rank, c, sector, note))
    for _, c, sector, note in sorted(ranked):
        yield c, sector, panel.prices[day].get(c), note
