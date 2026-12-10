"""Dated stock characteristics for evidence-first strategy research."""
from bisect import bisect_right
from collections import defaultdict
from datetime import date, timedelta

import numpy as np

from .. import factor_library
from ..research_statements import QUALITY_FIELDS
from ..research_panel import stock_key
from .cross_panel import CrossPanel, available

FIT_DAYS = 40
SCORE_DAYS = 20
FIELDS = {
    **{key: label for key, label, _ in QUALITY_FIELDS},
    "residual_momentum": "40 日拟合后 20 日标准化残差动量（市场、同行、规模、价值）",
    "relative_momentum_20": "20 日原始动量",
    "earnings_acceleration": "已披露净利润同比较前一财季的变化",
    "earnings_yoy": "已披露净利润同比",
    "industry_momentum": "当时同业 20 日收益中位数",
    "industry_relative_momentum": "20 日动量减同业中位数",
    "amount_ratio_20": "当日成交额／此前 20 日均额",
    "value_yield": "正市净率倒数",
    "low_volatility": "负 20 日日收益均方根",
}


def residual_scores(stock, market, styles):
    """Industry peers exclude the subject. Fit betas before the scoring window."""
    n = len(stock)
    if n < 8:
        return np.full(n, np.nan)
    peers = (stock.sum(axis=0) - stock) / (n - 1) - market
    common = np.column_stack((market, styles))
    design = np.concatenate((np.broadcast_to(common, (n, *common.shape)), peers[..., None]), axis=2)
    fit = design[:, :FIT_DAYS]
    mean = fit.mean(axis=1, keepdims=True)
    scale = fit.std(axis=1, keepdims=True)
    good = (scale > 1e-10).all(axis=(1, 2))
    result = np.full(n, np.nan)
    normalized = (fit[good] - mean[good]) / scale[good]
    if not len(normalized):
        return result
    u, s, vh = np.linalg.svd(normalized, full_matrices=False)
    stable = s[:, -1] > s[:, 0] * 1e-6
    ids = np.flatnonzero(good)[stable]
    y = stock[ids, :FIT_DAYS]
    y_mean = y.mean(axis=1, keepdims=True)
    beta = (vh[stable].transpose(0, 2, 1) @ (
        (u[stable].transpose(0, 2, 1) @ (y-y_mean)[..., None]) / s[stable, :, None]
    )).squeeze(-1)
    fitted = (normalized[stable] @ beta[..., None]).squeeze(-1)
    noise = (y-y_mean-fitted).std(axis=1)
    later = (design[ids, FIT_DAYS:] - mean[ids]) / scale[ids]
    unexplained = (stock[ids, FIT_DAYS:] - y_mean - (later @ beta[..., None]).squeeze(-1)).mean(axis=1)
    result[ids] = np.divide(unexplained, noise, out=np.full_like(noise, np.nan), where=noise > 1e-8)
    return result


class ResearchPanel(CrossPanel):
    def __init__(self, root, store, first, end, **kwargs):
        super().__init__(root, store, first, end, **kwargs)
        self.feature_days = list(self.features.dates)
        self.styles = factor_library.read(root, self.feature_days[0] if self.feature_days else first, end)
        self.filing_versions = defaultdict(list)
        for row in self.facts.versions:
            self.filing_versions[row["code"], row["period"]].append(row)

    def acceleration(self, raw_code, day, filing):
        if filing is None or filing["profit"] is None:
            return None
        end = date.fromisoformat(filing["period"])
        quarter_start = end.replace(month=end.month-2, day=1)
        prior = str(quarter_start - timedelta(days=1))
        timeline = self.filing_versions.get((raw_code, prior), ())
        index = bisect_right(timeline, day + "T15:00:00", key=lambda row: row["effective"])
        previous = timeline[index - 1]["profit"] if index else None
        return available(filing["profit"] - previous) if previous is not None else None

    def rows(self, day):
        rows = super().rows(day)
        if not rows:
            return rows
        groups = defaultdict(list)
        for code, row in rows.items():
            row["earnings_acceleration"] = self.acceleration(code, day, self.facts.report(code, day + "T15:00:00"))
            row["residual_momentum"] = row["industry_momentum"] = row["industry_relative_momentum"] = None
            row["value_yield"] = 1 / row["pb"] if row["pb"] and row["pb"] > 0 else None
            row["low_volatility"] = -row["volatility_20"] if row["volatility_20"] is not None else None
            if row["industry"] and row["relative_momentum_20"] is not None:
                groups[row["industry"]].append(code)
        for codes in groups.values():
            if len(codes) >= 8:
                median = float(np.median([rows[c]["relative_momentum_20"] for c in codes]))
                for code in codes:
                    rows[code]["industry_momentum"] = median
                    rows[code]["industry_relative_momentum"] = rows[code]["relative_momentum_20"] - median
        self.add_residual(day, rows, groups)
        return rows

    def style_window(self, day):
        end = self.features.dates[day]
        start = end - FIT_DAYS - SCORE_DAYS
        if start < 0:
            return [], [], {"indexWarmup": FIT_DAYS + SCORE_DAYS - end}
        days = self.feature_days[start:end+1]
        missing, values = {}, []
        for prior, stamp in zip(days, days[1:]):
            row = self.styles.get(stamp, {})
            formed = row.get("formed")
            if not row:
                missing[stamp] = "缺风格档案"
                continue
            if row.get("prior") != prior or not formed or formed >= prior:
                missing[stamp] = "风格形成时点或指数交易日不连续"
                continue
            observation = [available(row["values"][k]) for k in ("size", "value")]
            if any(v is None for v in observation):
                missing[stamp] = "缺规模或价值因子收益"
                continue
            values.append(observation)
        return days, values, missing

    def add_residual(self, day, rows, groups):
        dates, values, missing = self.style_window(day)
        if missing:
            return
        end = self.features.dates[day]
        start = end - FIT_DAYS - SCORE_DAYS
        market = np.asarray([self.index[d] for d in dates])
        market = market[1:] / market[:-1] - 1
        styles = np.asarray(values, dtype=float)
        for codes in groups.values():
            columns = self.features.keys.get_indexer([stock_key(code) for code in codes])
            eligible = (columns >= 0) & (self.features.streak[end, columns] >= len(dates))
            if eligible.sum() < 8:
                continue
            closes = self.features.close[start:end+1, columns[eligible]].T
            residual = residual_scores(closes[:, 1:] / closes[:, :-1] - 1, market, styles)
            for code, value in zip(np.asarray(codes)[eligible], residual):
                rows[code]["residual_momentum"] = available(value)

    def residual_coverage(self, day):
        _, _, gaps = self.style_window(day)
        members = self.members.get(day, {})
        industry = self.facts.industries(day)
        end = self.features.dates[day]
        eligible = defaultdict(int)
        missing_industry = complete_prices = 0
        for key, member in members.items():
            column = self.features.keys.get_loc(key)
            if self.features.streak[end, column] < FIT_DAYS + SCORE_DAYS + 1:
                continue
            complete_prices += 1
            group = industry.get(member["code"])
            if group:
                eligible[group] += 1
            else:
                missing_industry += 1
        actual = (sum(row["residual_momentum"] is not None for row in self.rows(day).values())
                  if not gaps and eligible else 0)
        group_ready = sum(n for n in eligible.values() if n >= 8)
        return dict(day=day, members=len(members), completePriceWindows=complete_prices,
                    missingIndustry=missing_industry, peerReady=group_ready, styleGaps=gaps,
                    regressionUnusable=group_ready-actual if not gaps else None, usable=actual)


MARKET_FIELDS = {
    "market_return_5": "沪深300截至信号收盘的五日收益",
    "market_return_20": "沪深300截至信号收盘的二十日收益",
    "market_breadth_20": "当期可计算二十日动量的证券中上涨占比",
}


class ClockedPanel(ResearchPanel):
    def rows(self, day):
        rows = super().rows(day)
        if not rows:
            return rows
        index = self.features.dates[day]
        returns = [r["relative_momentum_20"] for r in rows.values() if r["relative_momentum_20"] is not None]
        state = {f"market_return_{n}": (self.index[day] / self.index[self.feature_days[index-n]] - 1 if index >= n else None)
                 for n in (5, 20)}
        state["market_breadth_20"] = sum(v > 0 for v in returns) / len(returns) if returns else None
        for row in rows.values():
            row.update(state)
        return rows
