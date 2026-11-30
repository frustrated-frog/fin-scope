"""Reprice implementable alternatives at a past decision, using only preceding closes."""

from copy import copy
from datetime import datetime
from statistics import fmean

from .allocation_options import build, rule_choice
from .alpha import session_at
from .classic_recipe import Recipe
from .engine import position_details


def evaluate(source, query, replay):
    frames = source["frames"]
    decisions = [
        d
        for d in source["history"]["decisions"]
        if d["at"] in frames and not d.get("skipped")
    ]
    dates = sorted({d["at"][:10] for d in decisions})
    if not dates:
        raise ValueError("此版本没有可比较的历史调仓决策")
    day = query.date or dates[-1]
    options = [d for d in decisions if d["at"][:10] == day]
    if not options:
        raise ValueError("所选交易日缺少历史配置决策")
    decision = options[0]
    at = decision["at"]
    end = datetime.fromisoformat(at)
    expires = session_at(end, 3)
    if expires is None:
        raise ValueError("交易日历未覆盖三日情景期限")
    book = replay([source], [query.capital], query, book_at=at)
    recipe = Recipe.model_validate(source["recipe"])
    codes = set(book["positions"]) | set(decision["targets"])
    histories, signals = {}, {}
    windows = {c: [] for c in codes}
    for t, bars in frames.items():
        if t > at:
            break
        for c in codes & bars.keys():
            b = bars[c]
            if b.actions:
                windows[c].clear()
            if t[11:16] == "15:00":
                windows[c].append(dict(at=t, close=b.close))
    for c in codes:
        bar = frames[at].get(c)
        if not bar:
            continue
        completed = windows[c][-recipe.riskWindow - 1 :]
        point = copy(bar)
        point.dailyWindow = completed
        point.observed_at = end
        point.estimated_volume = bar.estimated
        histories[c] = [point]
        returns = [
            b["close"] / a["close"] - 1 for a, b in zip(completed, completed[1:])
        ]
        gain = fmean(returns) * 3 if len(returns) == recipe.riskWindow else None
        signals[c] = dict(
            at=at,
            expires=expires.isoformat(),
            expectedReturn=gain,
            id=c,
            formationPrice=bar.close,
            score=decision["targets"].get(c, 0),
        )
    alternatives = build(
        book,
        decision["targets"],
        signals,
        histories,
        recipe,
        end,
        {},
        risk_aversion=query.aversion,
        cost_scale=query.costs,
    )
    return dict(
        day=day,
        dates=dates,
        at=at,
        equity=book["equity"],
        cash=book["cash"],
        window=recipe.riskWindow,
        positions=position_details(book, end),
        alternatives=alternatives,
        choice=rule_choice(alternatives)["key"],
    )
