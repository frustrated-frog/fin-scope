"""Out-of-sample rank checks of frozen Ridge factors before portfolio selection."""
from collections import defaultdict

from . import factor_proposal, signal_diagnostics, tail_model


PRICED = "可买且可估值"
LIQUID = "退出可成交样本"


def evidence(panel, joined, split, budget, fits, development):
    reference = fits["原毛收益"]
    factors = reference["features"]
    groups = {name: {PRICED: defaultdict(list), LIQUID: defaultdict(list)}
              for name in (*factors, *fits)}
    coverage = {profile: dict(rows=0, blocked=0, partial=0) for profile in ("开发窗口", "留出窗口")}

    def record(row, side):
        fill = row["execution"]
        if fill is None:
            return None
        values = factor_proposal.factor_values(reference["formulas"], row["features"])
        if any(name not in values for name in factors):
            return None
        stats = coverage[side]
        stats["rows"] += 1
        stats["blocked"] += not row["exitExecutable"]
        stats["partial"] += 0 < fill["unsold"] < fill["bought"]
        return values

    for row in development:
        if row["exitDate"] < split:
            record(row, "开发窗口")
    for code, bars in panel.items():
        for row in tail_model.samples(code, bars, joined[code], net_budget=budget,
                                      include_execution=True, allow_blocked_exit=True):
            day = row["signalDate"]
            if day < split:
                continue
            values = record(row, "留出窗口")
            if values is None:
                continue
            scores = {name: values[name] for name in factors}
            for name, model in fits.items():
                scores[name] = model["intercept"] + sum(w*(values[feature]-mu)/scale
                    for feature, mu, scale, w in zip(model["features"], model["mean"], model["scale"], model["coefficients"]))
            for name, score in scores.items():
                observed = (code, score, row["execution"]["target"])
                groups[name][PRICED][day].append(observed)
                if row["exitExecutable"]:
                    groups[name][LIQUID][day].append(observed)
    reference_ranks = ranks(groups["同样本毛收益"][PRICED])
    ranking_matches = {}
    for name in fits:
        other = ranks(groups[name][PRICED])
        ranking_matches[name] = dict(days=len(reference_ranks), full=sum(r == other[d] for d, r in reference_ranks.items()),
                                     topThree=sum(r[:3] == other[d][:3] for d, r in reference_ranks.items()))
    return dict(coverage=coverage, rankingMatches=ranking_matches,
                rows={name: {label: signal_diagnostics.compare(dates) for label, dates in rounds.items()}
                      for name, rounds in groups.items()})


def ranks(groups):
    return {day: [r[0] for r in sorted(rows, key=lambda r: (-r[1], r[0]))] for day, rows in groups.items()}
