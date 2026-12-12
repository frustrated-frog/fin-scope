"""Timing and single-rule comparisons on a frozen, daily, portfolio-aware Astra ranking."""
from collections import defaultdict
from enum import StrEnum
from math import isfinite
from statistics import median

import pandas as pd

from ..research_panel import stock_key, valid_bar
from .cross_allocation import RankedTargets, _index_move
from .cross_cycle import RepeatEntry, prioritize, scale_budget
from .cross_focus import marginal_budget, tilt_winner, value_scores
from .cross_opportunity import adjust, reorder as rerank
from .cross_position import StagedProfit, tilt_entries
from .cross_rotation import RankHistory, compare
from .cross_timing import ReentryDelay, Regime, holding_indicators


class Rule(StrEnum):
    ORIGINAL = "原策略"
    CHASE = "追涨"
    PULLBACK = "趋势回调"
    STABLE = "回调企稳"
    TRAIL = "移动止盈"
    FADE = "趋势衰减"
    LOSS = "亏损退出"
    QUALITY = "综合选股"
    MARKET = "弱市等企稳"
    CONFIRM = "相对强度止盈"
    DELAY = "止盈后缓买"
    ADAPTIVE = "择时与止盈"
    REBOUND = "弱市反弹入场"
    VOL_TRAIL = "波动止盈"
    ROTATE = "强弱换仓"
    FLEX = "反弹与波动止盈"
    PERSIST = "连续领先换仓"
    DECAY_ROTATE = "转弱再换仓"
    STAGED = "强势分批止盈"
    TILT = "新仓排名倾斜"
    TILT_TRAIL = "倾斜与波动止盈"
    MANAGED = "换仓、分批与倾斜"
    QUALIFIED = "连续达标换仓"
    NO_REFILL = "分批后不回补"
    GROWTH = "盈利与现金改善"
    INDUSTRY = "行业景气"
    INFLOW = "持续净流入"
    BLEND = "三项联合选股"
    EXTEND = "强势续持"
    SHORTEN = "弱势早退"
    DURATION = "强留弱退"
    OPPORTUNITY = "联合选股与持有"
    DURABLE = "盈利持续性"
    REENTRY = "回调后二次入场"
    REGIME = "全仓动态预算"
    REGIME_NEW = "仅新仓动态预算"
    DURABLE_REENTRY = "持续盈利与再入场"
    DURABLE_REGIME = "持续盈利与动态仓位"
    REENTRY_REGIME = "再入场与动态仓位"
    CYCLE = "三项联合"
    PEER_VALUE = "同行相对估值"
    FAIR_GROWTH = "盈利持续性与估值"
    BUFFER = "弱市只减新增预算"
    RECOVERY = "反弹后延续预算"
    TWO = "两只集中持仓"
    FOUR = "四只分散持仓"
    WINNER = "优势持仓加仓"
    FOCUS = "估值、反弹与加仓"


ENTRY = (Rule.CHASE, Rule.PULLBACK, Rule.STABLE)
EXIT = (Rule.TRAIL, Rule.FADE, Rule.LOSS)
PERSISTENT = (Rule.PERSIST, Rule.DECAY_ROTATE, Rule.MANAGED, Rule.QUALIFIED)
STAGED = (Rule.STAGED, Rule.MANAGED, Rule.NO_REFILL)
TILTED = (Rule.TILT, Rule.TILT_TRAIL, Rule.MANAGED)
VARIABLE = (Rule.VOL_TRAIL, Rule.FLEX, Rule.TILT_TRAIL)
REBOUND_FILTER = (Rule.REBOUND, Rule.FLEX)
TRAILING = (Rule.TRAIL, Rule.CONFIRM, Rule.DELAY, Rule.ADAPTIVE, *VARIABLE, *STAGED)
MARKET_FILTER = (Rule.MARKET, Rule.ADAPTIVE, *REBOUND_FILTER)
CONFIRMATION = (Rule.CONFIRM, Rule.ADAPTIVE, *STAGED)
FOLLOW_UP = (Rule.QUALIFIED, Rule.NO_REFILL)
SELECTION = (Rule.GROWTH, Rule.INDUSTRY, Rule.INFLOW, Rule.BLEND)
HOLDING = (Rule.EXTEND, Rule.SHORTEN, Rule.DURATION)
OPPORTUNITIES = (*SELECTION, *HOLDING, Rule.OPPORTUNITY)
EARNINGS = (Rule.DURABLE, Rule.DURABLE_REENTRY, Rule.DURABLE_REGIME, Rule.CYCLE)
REPEAT = (Rule.REENTRY, Rule.DURABLE_REENTRY, Rule.REENTRY_REGIME, Rule.CYCLE)
BUDGET = (Rule.REGIME, Rule.REGIME_NEW, Rule.DURABLE_REGIME, Rule.REENTRY_REGIME, Rule.CYCLE)
CYCLES = frozenset((*EARNINGS, *REPEAT, *BUDGET))
PRICED = (Rule.PEER_VALUE, Rule.FAIR_GROWTH, Rule.FOCUS)
MARGINAL = (Rule.BUFFER, Rule.RECOVERY, Rule.FOCUS)
SEATS = {Rule.TWO: 2, Rule.FOUR: 4}
FOCUS_RULES = frozenset((*PRICED, *MARGINAL, *SEATS, Rule.WINNER))
DESCRIPTION = {
    Rule.PEER_VALUE: "前两倍席位的新候选按市盈率相对同行中位数从低到高排。剔除自身后至少 8 家正市盈率同行。非正或缺数时保留原位。",
    Rule.FAIR_GROWTH: "在近三季净利增长季数与连续增长季数之和上，加两倍同行估值分（同行市盈率中位数除以自身与同行中位数之和）。只调整前两倍席位的新候选，缺数不动。",
    Rule.BUFFER: "弱市仅保留新开仓、加仓增量的 75%，持平和减仓沿用原目标。反弹当日或非弱市恢复原预算。仍按次日开盘整手成交。",
    Rule.RECOVERY: "弱市只缩减新增预算。指数收涨且过半个股上涨时恢复原预算，随后两个连续弱市交易日维持，行情中断或离开弱市即重置。",
    Rule.TWO: "将分配上限改为两只，沿用原候选名单、准入预算、总仓位、单股上限和分配方式。实际持股数以收盘为准。",
    Rule.FOUR: "将分配上限改为四只，不放宽原候选准入。仍按原仓位上限和分配方式撮合，整手不足时可能少于四只。",
    Rule.WINNER: "目标中首位持仓含费浮盈且 20 日上涨、跑赢指数时，从末位转移至多 10 个百分点。首位不超过 45% 和原上限，末位至少留一手，保护最低持有期。",
    Rule.FOCUS: "先按盈利持续性和同行估值选股，弱市缩减新增资金，反弹后延续两日。未缩减预算时再检查优势持仓加仓。沿用原席位数。",
    Rule.DURABLE: "只排前两倍席位的新候选。近三季单季净利润同比增长季数加最近连续增长季数，去年同期须盈利。缺数、原持仓和同分顺序不动。",
    Rule.REENTRY: "清仓日起 10 个交易日内，20 日涨幅须为正且跑赢沪深 300，离场后曾收低于清仓日收盘、随后当日收涨才可再买。未通过留现金。",
    Rule.REGIME: "按沪深 300 和全市场 20 日上涨占比调整原目标。偏强保留 100%，分化或弱市反弹保留 75%，偏弱保留 50%，样本不足沿用原目标。",
    Rule.REGIME_NEW: "仅缩放新开仓目标，已有仓位沿用原策略。偏强或样本不足保留 100%，分化或弱市反弹保留 75%，偏弱保留 50%。",
    Rule.DURABLE_REENTRY: "先对新候选按盈利持续性排序，再检查清仓后十个交易日内的二次入场。未通过的目标留现金。",
    Rule.DURABLE_REGIME: "新候选按盈利持续性排序，原策略分配后按市场强弱缩放全部目标仓位。",
    Rule.REENTRY_REGIME: "先检查清仓后的回调与企稳，未通过留现金，再按市场强弱调整剩余目标。",
    Rule.CYCLE: "依次执行近三季盈利持续性排序、清仓后十个交易日内的强势回调再入场检查和全组合动态仓位。未通过的目标不递补。",
    Rule.GROWTH: "按已披露的净利润同比增速与近四季经营现金流占平均资产比重的环比变化，等权调整新仓排名。金融行业不计现金指标。",
    Rule.INDUSTRY: "在初筛前剔除自身，至少 8 家可比同行。按同行盈利同比增长占比与二十日上涨占比等权调整新仓排名。",
    Rule.INFLOW: "按此前五个连续交易日主力净流入天数、累计净流入占同期成交额的比重等权调整新仓排名。资金为事后补取。",
    Rule.BLEND: "盈利与现金改善、行业景气、持续净流入三项等权。只调整资料完整的新仓排名，资金为事后补取。",
    Rule.EXTEND: "原策略因排名准备卖出时，含费浮盈、二十日上涨且五日涨幅为正并跑赢沪深 300 的股票优先续持。原策略剔除仍退出。",
    Rule.SHORTEN: "所有在仓批次满足最低持有期后，含费浮亏且五日下跌并跑输沪深 300 时提前退出。",
    Rule.DURATION: "同时采用强势续持和弱势早退。保留原策略的最低持有期、强制退出和整手限制。",
    Rule.OPPORTUNITY: "先按强留弱退调整原持仓，再以三项联合选股补足新仓。原策略剔除仍退出，资金为事后补取。",
    Rule.QUALIFIED: "同一候选对同一持仓连续三个交易日均可换仓，且每天都满足排名、正涨幅、领先幅度和成本要求，才发出换仓目标。",
    Rule.NO_REFILL: "沿用强势分批止盈，首次回落后直至卖清不再加仓。持仓不足两手时保留原股数上限，原策略仍可减仓或退出。",
    Rule.PERSIST: "在强弱换仓基础上，同一候选须连续三个交易日排名领先同一持仓，缺报价或缺排名重新计数。",
    Rule.DECAY_ROTATE: "候选连续三日领先并过成本门槛后，原持仓近五日收益还须非正且不高于沪深 300 同期收益。",
    Rule.STAGED: "浮盈达 6% 后回落 3%，近五日强于沪深 300 时先卖一半，按整手向下取整，创收盘新高前不回补。回落达 6% 或回落仍达 3% 且不再领先时退出。",
    Rule.TILT: "同日新仓中从末位向首位转移至多 5 个百分点，首位不超过 40% 和原上限。按收盘估算须能多买整手，保留其他席位，次日开盘重新计算。",
    Rule.TILT_TRAIL: "新仓按排名倾斜，同时在浮盈达到 6% 后使用波动止盈。可分别与单独倾斜及波动止盈比较。",
    Rule.MANAGED: "连续领先且持仓转弱才换仓，盈利回落时按相对强度分批止盈，同日新仓按排名倾斜。分批保护仅限制对应持仓，原策略退出优先。",
    Rule.REBOUND: "弱市中，沪深 300 当日上涨且超过半数有效股票收涨时，恢复原版新仓准入。其余弱市日仍要求个股回调企稳。",
    Rule.VOL_TRAIL: "浮盈达 6% 后，在启动或创收盘新高时按近 20 个交易日的日波动率 × 1.5 设回落线，限定 2% 至 6%。缺波动数据时用 3%。",
    Rule.ROTATE: "原版持股数达上限且保留全部持股时，比较排名靠后的可换持仓与更高排名候选。候选近五日上涨且涨幅差超过整手调仓成本率才换，每日最多一只。",
    Rule.FLEX: "同时使用弱市反弹入场与波动止盈，仍按原版选股与分配资金。",
    Rule.MARKET: "沪深 300 二十日下跌且同期上涨股票不足一半时，新仓须此前四日累计下跌、当日收平或上涨。未买入的预算留作现金。",
    Rule.CONFIRM: "浮盈达到 6% 后，收盘自峰值回落 3% 且近五日不强于沪深 300 时退出。回落达 6% 或缺相对强度时，沿用移动止盈。",
    Rule.DELAY: "沿用 6% 启动、回落 3% 的移动止盈。实际卖清后，接下来五个交易日不开回同一只股票，预算留作现金。",
    Rule.ADAPTIVE: "弱市只开企稳新仓，盈利持仓同时用相对强度确认止盈。保留原策略的卖出条件，不延迟买回。",
    Rule.ORIGINAL: "独立运行冻结的原主策略，所有版本沿用相同候选、仓位约束与撮合规则。",
    Rule.CHASE: "仅当日和近五日收益都为正时允许新开仓。",
    Rule.PULLBACK: "近二十日上涨、近五日回调时允许新开仓。",
    Rule.STABLE: "此前四日累计下跌、当日收平或上涨时允许新开仓。",
    Rule.TRAIL: "持仓收盘浮盈达到 6% 后，从持有期收盘峰值回落 3% 时退出。",
    Rule.FADE: "持仓近五日收益和二十日收益同时转为非正时退出。",
    Rule.LOSS: "按实际含费成本计算，收盘浮亏达到 6% 时退出。",
    Rule.QUALITY: "新仓原排名占一半。余下按行业二十日涨幅中位数（至少 8 只）、前日主力净流入占成交额、经营现金流 / 平均资产分配 40%、30%、30%。沪深 300 近二十日下跌时改为 20%、20%、60%。",
}


def admits(rule, row):
    today = row.get("return_1")
    week = row.get("momentum_5")
    month = row.get("relative_momentum_20")
    if week is None:
        return False
    if rule == Rule.CHASE:
        return today is not None and today > 0 and week > 0
    if rule == Rule.PULLBACK:
        return month is not None and month > 0 and week < 0
    # (1 + week) / (1 + today) < 1, without a division at the boundary.
    return today is not None and today >= 0 and week < today


def industry_strength(rows):
    groups = defaultdict(list)
    for row in rows.values():
        sector = row.get("industry")
        value = row.get("relative_momentum_20")
        if sector and sector not in ("未分类", "未知") and value is not None:
            groups[sector].append(value)
    return {sector: median(values) for sector, values in groups.items() if len(values) >= 8}


def quality_scores(panel, day, rows, strength, flows):
    market = _index_move(panel, day)
    values = {}
    for code, row in rows.items():
        sector = strength.get(row.get("industry"))
        profit = row.get("cash_roa_ttm")
        previous, flow = flows.get((day, code), (None, None))
        if sector is None or profit is None or market is None or flow is None or previous >= day:
            continue
        bar = panel.prices.get(stock_key(code), {}).get(previous)
        if valid_bar(bar, False) and len(bar) > 4 and bar[4] and isfinite(bar[4]) and bar[4] > 0:
            values[code] = (sector, flow / bar[4], profit)
    if not values:
        return {}
    ranks = pd.DataFrame.from_dict(values, orient="index").rank(pct=True)
    weights = [.2, .2, .6] if market < 0 else [.4, .3, .3]
    return ranks.dot(weights).to_dict()


class Variant:
    """One independent book per rule and sample. Only completed closes can update the peak."""

    def __init__(self, parent, rule, panel, scores, market=None, opportunities=None, histories=None, valuations=None):
        self.parent = parent
        self.rule = rule
        self.panel = panel
        self.scores = scores
        self.opportunities = opportunities or {}
        self.histories = histories or {}
        self.valuations = valuations or {}
        self.promoted = {}
        self.repeat = RepeatEntry() if rule in REPEAT else None
        self.peaks = {}
        self.market = market or {}
        self.signals = defaultdict(list)
        self.delay = ReentryDelay()
        self.plan = None
        self.history = RankHistory() if rule in PERSISTENT else None
        self.profit = StagedProfit() if rule in STAGED else None

    def manage_focus(self, day, weights, policy, book, rows, raw):
        if not weights or self.rule in SEATS:
            return weights
        events = self.signals[day]
        scale = None
        if self.rule in MARGINAL:
            weights, scale = marginal_budget(weights, book, self.market, day, events, carry=self.rule != Rule.BUFFER)
        if self.rule == Rule.WINNER or (self.rule == Rule.FOCUS and scale == 1):
            weights = tilt_winner(self.plan, weights, policy, book, rows, raw, day, self.market[day], events)
        events.extend(self.promoted[c] for c in weights if c in self.promoted)
        return weights

    def manage(self, day, weights, policy, book, rows, raw):
        if self.rule in FOCUS_RULES:
            return self.manage_focus(day, weights, policy, book, rows, raw), policy
        if self.rule in CYCLES:
            if not weights:
                return weights, policy
            weights = weights.copy()
            events = self.signals[day]
            for code in list(weights):
                if self.repeat and code in self.repeat.sold:
                    event = self.repeat.check(self.panel, day, code, rows.get(code, {}), self.market[day])
                    events.append(event)
                    if event["kind"] == "WAIT":
                        del weights[code]
                        continue
                if code in self.promoted:
                    events.append(self.promoted[code])
            if self.rule in BUDGET:
                weights = scale_budget(weights, book["positions"], self.market[day], events,
                                       new_only=self.rule == Rule.REGIME_NEW)
            return weights, policy
        if self.plan and self.rule in OPPORTUNITIES:
            state = self.market.get(day)
            component = self.rule.name if self.rule in SELECTION else None
            return adjust(self.plan, weights, policy, book, rows, raw, self.panel, day, self.signals[day],
                          metrics=self.opportunities.get(day),
                          component="BLEND" if self.rule == Rule.OPPORTUNITY else component,
                          extend=self.rule in (Rule.EXTEND, Rule.DURATION, Rule.OPPORTUNITY),
                          shorten=self.rule in (Rule.SHORTEN, Rule.DURATION, Rule.OPPORTUNITY),
                          index5=state.index5 if state else None)
        if self.history:
            self.history.record(day, self.plan, rows, raw)
        if self.profit:
            self.profit.apply(weights, policy, book, self.signals[day])
        if self.plan and (self.rule == Rule.ROTATE or self.history):
            market = self.market.get(day)
            weights, policy = compare(self.plan, weights, policy, book, rows, raw, self.panel, day,
                                      self.signals[day], history=self.history, index5=market.index5 if market else None,
                                      require_decay=self.rule in (Rule.DECAY_ROTATE, Rule.MANAGED),
                                      confirm_all=self.rule == Rule.QUALIFIED)
        if self.rule in TILTED:
            weights = tilt_entries(self.plan, weights, policy, book, raw, self.signals[day])
        return self.allow_targets(day, weights, book["positions"], rows), policy

    def allow_targets(self, day, weights, held, rows):
        # Apply after allocation. Never redistribute skipped budgets to the remaining positions.
        if not weights or self.rule not in (*MARKET_FILTER, Rule.DELAY):
            return weights
        if self.rule in MARKET_FILTER:
            state = self.market.get(day)
            if not state or state.regime != Regime.WEAK:
                return weights
            skipped = {c for c in weights.keys() - held.keys() if not admits(Rule.STABLE, rows.get(c, {}))}
            release = self.rule in REBOUND_FILTER and state.rebound
            kind = "RELEASE" if release else "SKIP"
        else:
            skipped = weights.keys() & self.delay.resume.keys()
            kind = "DELAY"
        for code in sorted(skipped):
            self.signals[day].append(dict(kind=kind, code=code, weight=weights[code]))
        if kind == "RELEASE":
            return weights
        return {c: w for c, w in weights.items() if c not in skipped}

    def trailing_exit(self, day, code, price, cost, row):
        bar = self.panel.prices.get(stock_key(code), {}).get(day)
        if not valid_bar(bar, False):
            return False
        # Adjusted closes give a comparable high across an ex-date, not a trade price.
        high, armed, limit, sigma = self.peaks.get(code, (bar[1], False, .03, None))
        start = not armed and round(price / cost - 1, 12) >= .06
        # Freeze the distance through a retracement. A selloff must not widen its own stop.
        if self.rule in VARIABLE and (start or (armed and bar[1] > high)):
            _, volatility = holding_indicators(self.panel, day, code, row)
            sigma = volatility if volatility is not None and volatility >= 0 else None
            limit = .03 if sigma is None else round(min(.06, max(.02, 1.5 * sigma)), 12)
        if self.profit and self.rule != Rule.NO_REFILL and bar[1] > high:
            self.profit.reset(code)
        high = max(high, bar[1])
        armed = armed or start
        self.peaks[code] = high, armed, limit, sigma
        retreat = round(1 - bar[1] / high, 12)
        if not armed or retreat < min(.03, limit):
            return False
        state = self.market.get(day)
        week = holding_indicators(self.panel, day, code, row)[0] if state or row is not None else None
        stronger = state and state.index5 is not None and week is not None and week > state.index5
        defer = retreat < limit or (self.rule in CONFIRMATION and stronger and retreat < .06)
        signal = dict(kind="DEFER" if defer else "EXIT", code=code, retreat=retreat, stock5=week)
        if self.rule in VARIABLE:
            signal.update(limit=limit, volatility20=sigma)
        self.signals[day].append(signal)
        return not defer

    def exits(self, day, held, rows):
        self.peaks = {c: v for c, v in self.peaks.items() if c in held}
        remove = set()
        for code, position in held.items():
            if position["stale"] or not position["averageCost"]:
                continue
            price, cost = position["price"], position["averageCost"]
            if self.rule == Rule.LOSS and price <= cost * .94:
                remove.add(code)
            elif self.rule == Rule.FADE:
                row = rows.get(code)
                if row is None:
                    key = stock_key(code)
                    row = self.panel.features.technical(day, [key]).loc[key]
                if all(row.get(k) is not None and row[k] <= 0 for k in ("momentum_5", "relative_momentum_20")):
                    remove.add(code)
            elif self.rule in TRAILING and self.trailing_exit(day, code, price, cost, rows.get(code)):
                remove.add(code)
        return remove

    def decide_cross_section(self, rows, day, *, capital, control, portfolio):
        plan = self.parent.decide_cross_section(rows, day, capital=capital, control=False, portfolio=portfolio)
        self.plan = plan if isinstance(plan, RankedTargets) else None
        if self.rule in FOCUS_RULES:
            self.promoted = {}
            if self.plan and self.rule in SEATS:
                self.plan = plan.model_copy(update={"slots": SEATS[self.rule]})
            if self.plan and self.rule in PRICED:
                history = None if self.rule == Rule.PEER_VALUE else self.histories.get(day, {})
                values = value_scores(self.valuations.get(day, {}), history)
                self.plan, self.promoted = prioritize(plan, portfolio["positionDetails"], values, valuation=True)
            return self.plan if self.plan else plan
        if self.rule in CYCLES:
            self.promoted = {}
            if self.plan and self.rule in EARNINGS:
                self.plan, self.promoted = prioritize(plan, portfolio["positionDetails"], self.histories.get(day, {}))
                return self.plan
            return plan
        if self.rule in (Rule.ORIGINAL, Rule.ROTATE, Rule.PERSIST, Rule.DECAY_ROTATE, Rule.QUALIFIED,
                         Rule.TILT, *OPPORTUNITIES):
            return plan
        held = portfolio["positionDetails"]
        if self.rule == Rule.DELAY:
            self.delay.settle(held, self.panel.features.dates[day])
        remove = self.exits(day, held, rows) if self.rule in EXIT or self.rule in TRAILING else set()
        if self.rule in TRAILING:
            # If the parent already called for an exit, do not attribute it to the new rule.
            if isinstance(plan, RankedTargets):
                eligible = set(plan.ranked)
            else:
                eligible = set(held if plan is None else plan)
            remove.intersection_update(eligible)
            if day in self.signals:
                self.signals[day] = [s for s in self.signals[day] if s["code"] in eligible]
            if self.rule == Rule.DELAY:
                self.delay.pending.update(remove)
        if plan is None:
            if not remove:
                return None
            return {c: p["weight"] for c, p in held.items() if c not in remove and p["weight"] > 0}
        if not isinstance(plan, RankedTargets):
            if plan:
                raise ValueError("单项研究只适用于返回 ranked 的持仓策略")
            return plan
        if self.rule in ENTRY:
            ranked = [c for c in plan.ranked if c in held or admits(self.rule, rows.get(c, {}))]
        elif self.rule == Rule.QUALITY:
            ranked = rerank(plan.ranked, held, self.scores[day])
        else:
            ranked = [c for c in plan.ranked if c not in remove]
        if ranked == plan.ranked:
            return plan
        forecasts = {c: plan.expectedReturns[c] for c in ranked} if plan.expectedReturns is not None else None
        self.plan = plan.model_copy(update={"ranked": ranked, "expectedReturns": forecasts})
        return self.plan
