"""Job-scoped research tools. The worker exports only the pre-split development panel."""

from datetime import datetime
import gzip
import json
from pathlib import Path
import sys
from types import SimpleNamespace

from mcp.server.fastmcp import FastMCP

from . import classic_components, tail_model
from .classic_recipe import Recipe, program
from .timeframes import Timeframes
from .factor_library import bind
from .analysis import coverage, development_replay, factor_report
from .return_targets import selected_targets
from .selection_preview import SelectionPreview, preview, summary
from .signal_horizons import FactorWindowStudy
from .signal_portfolios import PortfolioStudy


def development_tools(config):
    context = json.loads(config.read_text())
    with gzip.open(context["developmentFile"], "rt") as stream:
        rows = json.load(stream)
    panel = {
        code: [
            SimpleNamespace(**bar, observed_at=datetime.fromisoformat(bar["at"]))
            for bar in bars
        ]
        for code, bars in rows.items()
    }
    tools = FastMCP("FinScope 量化研究")
    runs = 0
    factor_samples = {}
    return_labels = {}

    def audit(message):
        with config.with_name("tools.jsonl").open("a") as stream:
            stream.write("工具 · " + message + "\n")

    @tools.tool()
    def describe_dataset() -> dict:
        """Full development coverage per symbol, including complete sessions and known share volume."""
        audit("查询开发段覆盖")
        return coverage(panel)

    @tools.tool()
    def preview_selection(spec: SelectionPreview, offset: int = 0, limit: int = 5) -> dict:
        """Try filters and optional high/low tail pairs at one completed clock on each development day.
        Return missing and remaining counts, pair edges per condition, and estimated shares per independent
        seat (decision close plus buy costs, not a fill). Greedy disjoint pairs prefer gaps in listed order.
        Fractions for returns/ROE. Relative gap uses larger/smaller - 1. No orders or backtests."""
        result = preview(panel, spec, context["capital"])
        compact = summary(spec, result)
        config.with_name("selection-preview.json").write_text(json.dumps(compact, ensure_ascii=False))
        days = result.pop("days")
        offset = max(0, offset)
        page = days[offset:offset + min(10, max(1, limit))]
        audit(f"选股试算 · {result['sessions']} 日 · 有候选 {result['daysWithCandidates']} 日"
              + (f" · 可配对 {result['daysWithPairs']} 日" if spec.pair else ""))
        return dict(**result, stages=compact["stages"], days=page, nextOffset=offset + len(page) if offset + len(page) < len(days) else None)

    @tools.tool()
    def query_bars(
        symbol: str, start: str = "", end: str = "", offset: int = 0, limit: int = 48
    ) -> dict:
        """Page completed development bars by inclusive ISO date range. Offset indexes the filtered rows."""
        bars = [
            b
            for b in rows.get(symbol, [])
            if (not start or b["at"][:10] >= start) and (not end or b["at"][:10] <= end)
        ]
        offset = max(0, offset)
        page = bars[offset : offset + min(200, max(1, limit))]
        audit("按区间读取开发行情")
        return dict(
            total=len(bars),
            bars=[
                {**b, "volume": None if b["estimated_volume"] else b["volume"]}
                for b in page
            ],
            nextOffset=offset + len(page) if offset + len(page) < len(bars) else None,
        )

    @tools.tool()
    def experiment_memory(query: str = "") -> list:
        """Search prior hypotheses, candidate decisions and development results."""
        audit("检索研究记录")
        return [
            m
            for m in [*(context["mechanismStudies"] if isinstance(context.get("mechanismStudies"), list) else []), *context["memory"]]
            if query.casefold() in json.dumps(m, ensure_ascii=False).casefold()
        ][:12]

    library = context.get("factorLibrary", {})

    @tools.tool()
    def search_factors(query: str = "") -> list:
        """Find named reusable factor versions allowed at this development cutoff."""
        audit("查询独立因子库")
        return [
            {k: v[k] for k in ("id", "name", "version", "description")}
            for v in library.values()
            if query.casefold() in (v["name"] + " " + v["description"]).casefold()
        ][:40]

    @tools.tool()
    def read_factor(asset_id: str) -> dict:
        """Read the exact source and most recent eligible development evidence for a factor."""
        audit("读取冻结因子版本")
        v = library[asset_id]
        return dict(name=v["name"], source=v["source"], study=v["studies"][0])

    @tools.tool()
    def list_return_targets() -> dict:
        """Available factor evaluation target IDs and their signal, entry and exit definitions."""
        return selected_targets(None)

    def run(code):
        nonlocal runs
        if runs >= 4 or len(code) > 32000:
            raise ValueError("每次编写最多四次试跑，源码最多 32000 字")
        runs += 1
        audit(f"第 {runs} 次全开发段试跑")
        try:
            source, _ = bind(code, library)
            return development_replay(panel, source, context["image"], context["capital"], sdk_version=context.get("sdkVersion", 3))
        except (ValueError, TypeError, KeyError, ArithmeticError, OSError) as exc:
            audit("试跑失败 · " + str(exc).splitlines()[-1][:220])
            raise

    @tools.tool()
    def run_development_backtest(code: str) -> dict:
        """Run decide(ctx) and factors(bars) over the ENTIRE development interval, including execution costs."""
        metrics, observations = run(code)
        return dict(**metrics, factors=factor_report(panel, observations, label_cache=return_labels))

    @tools.tool()
    def evaluate_factor(code: str, targets: list[str] | None = None, window_study: FactorWindowStudy | None = None,
                        portfolio_study: PortfolioStudy | None = None) -> dict:
        """Evaluate development factor scores against return targets. Reuse identical code to change research
        settings without another sandbox run. window_study compares independent executable signal returns.
        portfolio_study compares continuous accounts with two lot allocations. Optional methods: EQUAL, SCORE, INVERSE_VOL, RISK_BUDGET, MIN_VARIANCE.
        Specify factor, signal_clock, capitals, counts, hold_days, exit_clock (bar end) and exposure."""
        requested = selected_targets(targets)
        if code not in factor_samples:
            _, observations = run(code + "\ndef decide(ctx):\n    return {'weights':{},'scores':{},'state':{}}")
            factor_samples[code] = observations, {}, set()
        else:
            audit("复用同一开发段因子评分")
        observations, reports, measured = factor_samples[code]
        missing = [label for label in requested if label not in measured]
        if missing:
            extra = factor_report(panel, observations, missing, label_cache=return_labels)
            for name, report in extra.items():
                if name in reports:
                    reports[name]["horizons"].update(report["horizons"])
                else:
                    reports[name] = report
            measured.update(missing)
        output = {name: {**report, "horizons": {k: report["horizons"][k] for k in requested}}
                  for name, report in reports.items()}
        for study in (window_study, portfolio_study):
            if study is not None and study.factor not in output:
                raise ValueError("开发段未输出指定因子，可用名称：" + "、".join(output))
        if window_study is not None:
            output[window_study.factor]["executableHorizons"] = window_study.evaluate(panel, observations, context["capital"])
        if portfolio_study is not None:
            result = portfolio_study.evaluate(panel, observations)
            output[portfolio_study.factor]["portfolios"] = dict(terms=result["terms"], signalDays=len(result["rankings"]),
                arms=[{k: v for k, v in arm.items() if k != "curve"} for arm in result["arms"]])
        return output

    @tools.tool()
    def classic_strategy_source(family: str, window: int = 6, allocation: str = "EQUAL",
                                rebalance: str = "DAILY", period: str = "15m") -> dict:
        """Get reusable operators and executable classic strategy source for 5m/15m development backtests.
        Families TREND/MOMENTUM/REVERSION/MULTI; allocations EQUAL/INVERSE_VOL/SCORE."""
        if period not in ("5m", "15m"):
            raise ValueError("标准 Python 研究窗口支持 5m/15m，日线历史窗口在经典策略运行时提供")
        recipe = Recipe(family=family, window=window, allocation=allocation, rebalance=rebalance, period=period)
        audit("读取经典策略组件")
        return program(recipe).model_dump()

    @tools.tool()
    def compute_features(at: str, period: str = "15m", window: int = 6) -> dict:
        """Compute SMA, EMA, ROC, volatility, SMA spread, reversal z-score, RSI, ATR, liquidity and
        cross-sectional momentum rank for the exact completed development timestamp supplied."""
        recipe = Recipe(family="MULTI", period=period, window=window)
        end = datetime.fromisoformat(at)
        if end.tzinfo is None:
            raise ValueError("时点须含时区，例如 +08:00")
        result = {}
        for code, bars in panel.items():
            state = Timeframes(candles=True, daily_window=True)
            recent = []
            for bar in bars:
                if bar.observed_at > end:
                    break
                state.update(bar.observed_at, bar)
                recent.append(dict(at=bar.observed_at.isoformat(), completedBars=state.candles.copy(),
                                   dailyWindow=state.daily_window))
                if len(recent) > 49:
                    recent.pop(0)
                if bar.observed_at == end:
                    value = classic_components.indicators(recent, recipe.model_dump())
                    if value:
                        result[code] = value
        audit("计算指定开发时点的经典金融指标")
        return dict(values=result, momentumRank=classic_components.percentiles({c: v["momentum"] for c, v in result.items()}))

    @tools.tool()
    def train_tail_ridge(features: list[str] | None = None, alpha: float = 20.) -> dict:
        """Fit a frozen Ridge model on completed development-only overnight labels. Select 1-4 of return5m, return15m, return60m, return1d, trend20d, trend60d."""
        audit("训练开发段尾盘 Ridge 模型")
        observations = [r for code, bars in panel.items() for r in tail_model.samples(code, bars)]
        model = tail_model.train(observations, "9999-12-31",
                                 tail_model.DEFAULT_FEATURES if features is None else features, alpha)
        return dict(model=model, code=tail_model.source(model), equalWeightCode=tail_model.source(model, equal=True))

    return tools


if __name__ == "__main__":
    development_tools(Path(sys.argv[1])).run(transport="stdio")
