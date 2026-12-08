"""Out-of-sample rank checks of frozen Ridge factors before portfolio selection."""
from collections import defaultdict
from datetime import datetime
from statistics import fmean

from . import factor_proposal, signal_diagnostics, tail_model
from .cross_targets import lot
from .engine import MIN_COMMISSION


PRICED = "可买且可估值"
LIQUID = "退出可成交样本"


def after_costs(frozen_source):
    """Apply an entry veto to the original gross-return model, using only its decision-time inputs."""
    return frozen_source + '''

original_decide = decide

def decide(ctx):
    decision = original_decide(ctx)
    for code, weight in list(decision['weights'].items()):
        if weight <= 0 or code in ctx['positionDetails']:
            continue
        price = ctx['bars'][code][-1]['close']
        lot = 200 if code.startswith(('688', '689')) else 100
        budget = min(ctx['cash'], ctx['equity'] * weight)
        shares = int(budget / price) // lot * lot
        while shares and price * shares + estimate_trade_cost('BUY', shares, price)['total'] > budget:
            shares -= lot
        fees = sum(estimate_trade_cost(side, shares, price)['total'] for side in ('BUY', 'SELL'))
        if shares == 0 or decision['scores'][code] * price * shares <= fees:
            del decision['weights'][code]
            decision['reasons'].pop(code, None)
    return decision
'''


def predict(model, values):
    return model["intercept"] + sum(w*(values[feature]-mu)/scale
        for feature, mu, scale, w in zip(model["features"], model["mean"], model["scale"], model["coefficients"]))


def candidate_values(code, bars, joined, split, budget, model):
    joined_at = datetime.fromisoformat(joined)
    for bar in bars:
        at = bar.observed_at
        if at.date().isoformat() < split or at < joined_at or at.strftime("%H:%M") != "14:45" or not bar.actionsVerified:
            continue
        if budget is not None and bar.close * lot(code) + MIN_COMMISSION > budget:
            continue
        inputs = factor_proposal.factor_inputs(bar.multiTimeframe, bar.completedBars)
        values = factor_proposal.factor_values(model["formulas"], inputs)
        if all(name in values for name in model["features"]):
            yield at, values


def selected_returns(candidates, outcomes):
    arms = {}
    for label, days in candidates.items():
        chosen = labeled = 0
        gross = []
        net = []
        daily_excess = []
        for day, rows in days.items():
            top = sorted(rows, key=lambda row: (-row[1], row[0]))[:3]
            chosen += len(top)
            observed = [outcomes[code, day] for code, _ in top if (code, day) in outcomes]
            if not observed:
                continue
            labeled += len(observed)
            gross.extend(r["target"] for r in observed)
            returns = [r["execution"]["target"] for r in observed]
            net.extend(returns)
            pool = [outcomes[code, day]["execution"]["target"] for code, _ in rows if (code, day) in outcomes]
            daily_excess.append(fmean(returns) - fmean(pool))
        arms[label] = dict(chosen=chosen, measured=labeled, days=len(daily_excess), gross=fmean(gross) if gross else None,
                           net=fmean(net) if net else None, positive=fmean(r > 0 for r in net) if net else None,
                           poolExcess=fmean(daily_excess) if daily_excess else None)
    return arms


def evidence(panel, joined, split, budget, fits, development):
    reference = fits["原毛收益"]
    factors = reference["features"]
    groups = {name: {PRICED: defaultdict(list), LIQUID: defaultdict(list)}
              for name in (*factors, *fits)}
    coverage = {profile: dict(rows=0, blocked=0, partial=0) for profile in ("开发窗口", "留出窗口")}
    eligible = {name: defaultdict(list) for name in (*factors, "原毛收益")}
    outcomes = {}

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
        for at, values in candidate_values(code, bars, joined[code], split, budget, reference):
            day = at.date().isoformat()
            for name in factors:
                eligible[name][day].append((code, values[name]))
            eligible["原毛收益"][day].append((code, predict(reference, values)))
        for row in tail_model.samples(code, bars, joined[code], net_budget=budget,
                                      include_execution=True, allow_blocked_exit=True):
            day = row["signalDate"]
            if day < split:
                continue
            values = record(row, "留出窗口")
            if values is None:
                continue
            outcomes[code, day] = row
            scores = {name: values[name] for name in factors}
            for name, model in fits.items():
                scores[name] = predict(model, values)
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
    return dict(coverage=coverage, rankingMatches=ranking_matches, selected=selected_returns(eligible, outcomes),
                rows={name: {label: signal_diagnostics.compare(dates) for label, dates in rounds.items()}
                      for name, rounds in groups.items()})


def ranks(groups):
    return {day: [r[0] for r in sorted(rows, key=lambda r: (-r[1], r[0]))] for day, rows in groups.items()}
