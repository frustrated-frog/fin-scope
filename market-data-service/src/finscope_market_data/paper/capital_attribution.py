"""Link daily money contributions to initial capital. Industry and style are parallel explanations."""
from pathlib import Path

from .. import factor_library, portfolio_covariance
from . import portfolio_evaluation as ev, strategy_ledger as ledger
from .engine import money


def add(totals, key, value):
    totals[key] = totals.get(key, 0.) + value


def link(state, spec, inputs, benchmark, sectors, weights):
    day = state["last"][:10]
    capital = ledger.close_summary(state)
    if not capital:
        return None
    rows = capital["rows"]
    totals = state.setdefault("performanceTotals", dict(capital={}, strategy={}, industry={}, style={},
        days=0, industryDays=0, styleDays=0))
    prior = state.get("performanceBase")
    previous = (prior or {}).get("rows", {})
    start = (prior or {}).get("equity", sum(r["opening"] for r in state["sleeves"].values()))
    end = state["book"]["equity"]
    change = 0.
    initial_weights = spec.budgets()
    for k, r in rows.items():
        old = previous.get(k) or dict(profit=0.,
            execution=0., fees=0., equity=state["sleeves"][k]["opening"])
        earned = r["profit"]-old["profit"]
        change += earned
        fee = r["fees"]-old["fees"]
        execution = r["execution"]-old["execution"]
        underlying = earned + fee - execution
        fixed_weight = initial_weights.get(k, 0.)*(1-(spec.capitalPolicy.reserve if spec.capitalPolicy else 0.))
        prior_nav = old.get("grossNav",1.)
        fixed = start*fixed_weight*(r["grossNav"]/prior_nav-1) if prior_nav > 0 else 0.
        add(totals["capital"], "strategy", fixed)
        add(totals["capital"], "allocation", underlying-fixed)
        add(totals["capital"], "execution", execution)
        add(totals["capital"], "fees", -fee)
        add(totals["strategy"], k, earned)
    totals["days"] += 1
    if prior:
        period = ev.attribution(prior["weights"], prior["benchmark"], prior["sectors"],
                                inputs["closes"], inputs["actions"], prior["day"], day)
        if period["available"]:
            totals["industryDays"] += 1
            for row in period["rows"]:
                dest = totals["industry"].setdefault(row["sector"], {})
                for field in ("allocation","selection","interaction"):
                    add(dest, field, start*row[field])
            add(totals, "industryBenchmark", start*period["benchmark"])
            add(totals, "industryResidual", change-start*period["gross"])
        else:
            add(totals, "industryUncovered", change)
        saved = factor_library.read(Path(inputs["path"]).parent, day, day).get(day)
        exposures = prior.get("exposures")
        if exposures is not None and saved and saved["prior"] == prior["day"] and all(saved["values"].get(k) is not None for k in exposures):
            totals["styleDays"] += 1
            explained = 0.
            for k,w in exposures.items():
                amount = start*w*saved["values"][k]
                add(totals["style"], k, amount)
                explained += amount
            add(totals["style"], "specificAndTrading", change-explained)
        else:
            add(totals["style"], "uncovered", change)
    else:
        add(totals, "industryUncovered", change)
        add(totals["style"], "uncovered", change)
    model = (state.get("decisionInput") or {}).get("model", {})
    if weights and model.get("used") != "STYLE6_V1" and hasattr(inputs.get("store"), "research_prices"):
        _, _, model = portfolio_covariance.fit(set(weights), set(weights), day, max(20,spec.policy.riskDays),
            "STYLE6_V1", Path(inputs["path"]).parent, inputs["store"])
    loads = model.get("loading", {}) if model.get("used") == "STYLE6_V1" else {}
    exposures = None
    if not weights or set(weights) <= loads.keys():
        exposures = {k: sum(w*loads[c][i] for c,w in weights.items()) for i,k in enumerate(model.get("groups", []))} if weights else {}
    state["performanceBase"] = dict(day=day, equity=end, rows=rows, weights=weights, benchmark=benchmark,
                                    sectors=sectors, exposures=exposures)
    total = sum(totals["strategy"].values())
    return dict(capital=dict(totals["capital"]), strategies=dict(totals["strategy"]), style=dict(totals["style"]),
                industry={k:dict(v) for k,v in totals["industry"].items()}, industryDays=totals["industryDays"],
                styleDays=totals["styleDays"], days=totals["days"], net=money(total),
                industryBenchmark=totals.get("industryBenchmark",0.), industryResidual=totals.get("industryResidual",0.),
                industryUncovered=totals.get("industryUncovered",0.), reconcile=money(total-sum(totals["capital"].values())))
