"""One intervention per book, using only the parent's current close and settled positions."""
from enum import StrEnum

from .cross_allocation import RankedTargets
from .cross_timing import Regime, lot_drawdown


class Trial(StrEnum):
    BASE = "原策略"
    COOL = "过热暂缓"
    CUT = "新仓连续走弱"
    GIVEBACK = "趋势跟踪止盈"
    LEADER = "强势继续持有"
    EXPAND = "转强恢复预算"
    WAIT = "回调再确认"
    REST = "清仓后缓买"
    TIME = "延后到期换手"


DESCRIPTIONS = {
    Trial.BASE: "复用归档主策略，按本组实际持仓独立决策。",
    Trial.COOL: "当日涨幅达到 5% 或近五日涨幅达到 10% 时，暂停该股新买，次日重新判断。",
    Trial.CUT: "建仓前五个收盘内连续两日低于持仓均价、最新浮亏达 3% 且继续下跌，次日退出。",
    Trial.GIVEBACK: "收盘浮盈曾达 4% 后，从持仓期收盘高点回落 2% 退出。近五日动量为正时放宽至 4%。",
    Trial.LEADER: "仍在原排名、浮盈且近五日涨幅达 3% 的持仓优先保留。原策略明确剔除的股票不保留。",
    Trial.EXPAND: "指数和市场宽度近二十日均偏强、近五日指数上涨时，新仓使用满仓等分预算，存量目标不增加。",
    Trial.WAIT: "新仓还须近五日动量高于 −3%，仅用当日收盘时可见数据。",
    Trial.REST: "实际卖清后暂停该股五个开盘的回补，部分卖出不计。",
    Trial.TIME: "原十自然日到期持仓延长至十五日，原有止损、止盈和趋势条件不变，优先保留已有仓位。",
}
QUALITY = (Trial.BASE, Trial.COOL, Trial.CUT, Trial.GIVEBACK, Trial.LEADER, Trial.EXPAND)
PULLBACK = (Trial.BASE, Trial.WAIT, Trial.GIVEBACK, Trial.REST, Trial.TIME)


class Intervention:
    def __init__(self, rule, runtime, panel, market):
        self.rule, self.runtime, self.panel, self.market = rule, runtime, panel, market
        self.step = 0
        self.history = {}
        self.blocked = {}
        self.signals = []
        self.skipped = {}
        self.plan = None

    def settle(self, book):
        self.step += 1
        held = book["positions"]
        for code in self.history.keys() - held.keys():
            del self.history[code]
            self.blocked[code] = self.step + 5
        for code, pos in held.items():
            count = sum(q for _, q in pos["lots"])
            gain = None
            if code not in book.get("stale", ()) and pos["cost"] > 0:
                gain = pos["price"] * count / pos["cost"] - 1
            self.history.setdefault(code, []).append(gain)

    def filter_new(self, code, row):
        if self.rule == Trial.COOL:
            return (row.get("return_1") or 0) >= .05 or (row.get("momentum_5") or 0) >= .10
        if self.rule == Trial.REST:
            return self.blocked.get(code, 0) > self.step
        if self.rule == Trial.WAIT:
            return row.get("momentum_5") is None or row["momentum_5"] <= -.03
        return False

    def exit(self, day, code, pos, row):
        gains = self.history[code]
        if pos["stale"] or gains[-1] is None:
            return False
        if self.rule == Trial.CUT:
            return (2 <= len(gains) <= 5 and gains[-2] is not None and gains[-1] <= -.03
                    and gains[-1] < gains[-2] < 0 and (row.get("return_1") or 0) < 0)
        if self.rule != Trial.GIVEBACK or not any(g is not None and g >= .04 for g in gains):
            return False
        drawdown = lot_drawdown(self.panel, code, pos["oldestLotDate"], day)
        return drawdown is not None and drawdown <= (-.04 if (row.get("momentum_5") or 0) > 0 else -.02)

    def ranking(self, day, plan, held, rows):
        keep, others = [], []
        if self.rule == Trial.TIME:
            for code, pos in sorted(held.items()):
                age = pos.get("holdingCalendarDays")
                gain = self.history[code][-1]
                if (code not in plan.ranked and age is not None and 10 <= age < 15
                        and gain is not None and -.06 < gain < .10 and (rows.get(code, {}).get("momentum_60") or 0) > 0):
                    keep.append(code)
        for code in plan.ranked:
            row = rows.get(code, {})
            if code not in held:
                if not self.filter_new(code, row):
                    others.append(code)
            elif not self.exit(day, code, held[code], row):
                if (self.rule == Trial.LEADER and (self.history[code][-1] or 0) > 0
                        and (row.get("momentum_5") or 0) >= .03):
                    keep.append(code)
                else:
                    others.append(code)
        return keep + others

    def decide_cross_section(self, rows, day, *, capital, control, portfolio):
        plan = self.runtime.decide_cross_section(rows, day, capital=capital, control=False, portfolio=portfolio)
        self.ranking_before = []
        self.ranking_after = []
        self.plan = None
        if not isinstance(plan, RankedTargets):
            if plan:
                raise ValueError("专项实验需要排序式持仓策略")
            return plan
        self.plan = plan
        self.ranking_before = list(plan.ranked)
        ranked = self.ranking(day, plan, portfolio["positionDetails"], rows)
        self.ranking_after = ranked
        edits = dict(ranked=ranked)
        if plan.expectedReturns is not None:
            edits["expectedReturns"] = {c: plan.expectedReturns[c] for c in ranked}
        return plan.model_copy(update=edits)

    def finish(self, day, weights, book, rows):
        if weights is None:
            return None
        held = book["positions"]
        if self.rule == Trial.EXPAND and self.plan:
            market = self.market[day]
            if market.regime == Regime.STRONG and (market.index5 or 0) > 0:
                fresh = weights.keys() - held.keys()
                if fresh:
                    increment = max(0., 1 - sum(weights.values())) / len(fresh)
                    cap = min(self.plan.maxWeight, 1 / self.plan.slots)
                    proposed = {c: min(w + increment, cap) if c in fresh and w < cap else w
                                for c, w in weights.items()}
                    if weights != proposed:
                        self.signals.append(dict(day=day, codes=sorted(fresh)))
                        weights = proposed
        if self.ranking_before != self.ranking_after:
            before = self.ranking_before[:self.plan.slots]
            after = self.ranking_after[:self.plan.slots]
            if before != after:
                self.signals.append(dict(day=day, codes=sorted(set(before) ^ set(after)) or after))
        excluded = held.keys() | weights.keys()
        # A short list such as the recovery program may have no runner-up. Keep its origin explicit.
        for source, candidates in (("RANK", self.ranking_after), ("SCREEN", rows)):
            alternative = next((c for c in candidates if c not in excluded), None)
            if alternative:
                self.skipped[day] = (alternative, source)
                break
        return weights
