"""FinScope Python strategy SDK. Only the Docker guest imports generated code."""

import json
import logging
import math
import os
import selectors
import shutil
import subprocess
import time
import uuid

from .cross_allocation import RankedTargets
from .timeframes import Timeframes
from .engine import COMMISSION_RATE, MIN_COMMISSION, SELL_TAX, SLIPPAGE, position_details

IMAGE = "python:3.12-slim"
DAILY_STATE_BYTES = 65536
DAILY_RESPONSE_BYTES = 262144
SDK = """Implement decide(ctx) using Python 3.12 standard library. At each completed five-minute bar,
ctx contains at (Shanghai ISO time), equity, cash, positions (code -> shares), state (your prior JSON object), positionDetails (each held code: shares, sellable, frozen, averageCost, oldestLotDate, holdingCalendarDays), session (MORNING or AFTERNOON),
costs (commissionRate, minimumCommissionCny, sellTaxRate, slippageRate). Respect sellable before targeting exits;

bars (available code -> chronological list of up to 49 dicts with open,high,low,close,amount,volume,at).
bar["completedBars"] maps 5m/15m/60m/1d to the latest fully observed candle with at,open,high,low,close,volume,amount. Check at before use. Missing candles or unknown volumes are never filled.
Call estimate_trade_cost(side, shares, price) for an estimated CNY commission, sell tax and slippage based on this decision price.
Access bar["multiTimeframe"] for completed return5m, return15m, return60m, return1d and 20/60-session trend20d/trend60d. Missing features mean insufficient complete trading intervals. Daily values update at 15:00.
Volume can be null for archived data and amount can be null for recent quotes. Be robust to short windows and missing symbols. Use deterministic
logic and only ctx. Return a dict weights (available code -> absolute desired portfolio weight, 0 exits,
omitted holds, nonnegative sum <= 1), scores (finite numeric scores for available codes including all
weight keys), state (small JSON dict). Optionally include reasons (target code -> brief Chinese reason for this rebalance). Execution, fees and T+1 belong to the simulator.
Module globals do not persist. Write a complete runnable strategy with your own named factor function,
position sizing, entry/exit and rebalance timing. For new research implement factors(bars):
return 1-4 named independent numeric factors, {factor_name:{available_code:finite_number}}.
Use these same factor functions in decide(ctx); expose each raw factor before mixing/ranking.
With short windows return the named factor mapped to {}. No portfolio inputs to factors(). Explain the hypothesis and factor in Chinese."""

DAILY_SDK = """For complete daily research jobs only, each latest bar may have researchFacts:
knownThrough (previous completed trading day), industry, valuation {day,cap,pe,pb},
filing {period,effective,roe,profit,revenue}, newsCoverageDays and events [{kind,at,published}].
filing.profit and filing.revenue are growth rates, NOT amounts. quarters (newest first, up to four
adjacent fiscal quarters) contains period, standalone-quarter operatingCashFlow and netProfit (consolidated CNY),
assetsStart and assetsEnd (quarter-boundary stocks, CNY). Missing periods/fields have null amounts.
New snapshots also provide quality with cash_conversion_ttm (x), accruals_to_assets, asset_growth_yoy,
cash_roa_ttm (decimal ratios), profitable_quarters (0–4). Cash-flow ratios exclude financial or unknown industries.
For cash conversion compare cash flow and net profit over identical complete periods; check denominator.
Older frozen snapshots may omit quarters. Use only these dates as observed. Missing or null facts mean unknown, not zero.
The latest bar can carry dailyWindow of completed daily candles. Both fields are available in factors(bars).
News observations cover prior sessions, not today's intraday news.
Keep state compact (maximum 64 KiB). Prefer the supplied dailyWindow over storing duplicate history;
store only strategy-specific state and prefer a bounded per-symbol memory."""

GUEST = """
import sys,json,contextlib,traceback
send=sys.stdout
def emit(message):
    print(json.dumps(message,allow_nan=False,separators=(',',':')),file=send,flush=True)
try:
    source=compile(json.loads(input()),'strategy.py','exec')
    compile_error=None
except SyntaxError:
    compile_error=traceback.format_exc(limit=2)[-1600:]
history={}
for line in sys.stdin:
    try:
        if compile_error:
            emit({"error":compile_error})
            continue
        with contextlib.redirect_stdout(sys.stderr):
            ns={}
            exec(source,ns)
            ctx=json.loads(line)
            if ctx.pop('_crossSection',False):
                if not ctx.pop('_revisionProbe',False):
                    emit({'result':ns['decide'](ctx)})
                    continue
                checks={}
                def revision_check(code, condition):
                    if (type(code) is not str or code in checks or
                            (condition is not None and type(condition) is not bool)):
                        checks['!invalid']=None
                    else:
                        checks[code]=condition
                    return condition
                if ns.setdefault('revision_check',revision_check) is not revision_check:
                    checks['!invalid']=None
                emit({'result':ns['decide'](ctx),'checks':checks})
                continue
            history={c:(history.get(c,[])+rows)[-49:] for c,rows in ctx['bars'].items()}
            for c,rows in history.items():
                last_ex=next((i for i in range(len(rows)-1,-1,-1) if rows[i].get('exDate')),None)
                for prior in rows[:-1]:
                    prior.pop('researchFacts',None)
                if last_ex is not None:
                    history[c]=rows[last_ex:]
            ctx['bars']={c:[dict(b) for b in rows] for c,rows in history.items()}
            signals={}
            report=ctx.pop('_factorReport',False)
            if ctx.pop('_estimateCosts',False):
                rates = ctx['costs'].copy()
                def estimate_trade_cost(side, shares, price):
                    if side not in ('BUY','SELL') or shares < 0 or price <= 0:
                        raise ValueError('invalid trade estimate')
                    gross = shares * price
                    commission = max(rates['minimumCommissionCny'], gross * rates['commissionRate']) if shares else 0
                    tax = gross * rates['sellTaxRate'] if side == 'SELL' else 0
                    slip = gross * rates['slippageRate']
                    return dict(commission=round(commission,2),sellTax=round(tax,2),slippage=round(slip,2),total=round(commission+tax+slip,2))
                ns['estimate_trade_cost']=estimate_trade_cost
            result=ns['decide'](ctx)
            if report:
                factor_ns={}
                exec(source,factor_ns)
                signals=factor_ns['factors']({c:[dict(b) for b in rows] for c,rows in history.items()})
        emit({'result':result,'factors':signals})
    except Exception:
        emit({'error':traceback.format_exc(limit=4)[-1600:]})
"""


def image_id():
    docker = shutil.which("docker")
    if not docker:
        raise ValueError("未找到 Docker CLI")
    result = subprocess.run(
        [docker, "image", "inspect", "--format", "{{.Id}}", IMAGE],
        capture_output=True,
        text=True,
        timeout=10,
    )
    if result.returncode:
        raise ValueError("请启动 Docker 并准备 python:3.12-slim 镜像")
    return result.stdout.strip()


class PythonStrategy:
    def __init__(self, program, image, *, collect_factors=False, sdk_version=3):
        self.collect_factors = collect_factors
        self.factor_values = {}
        self.factor_names = None
        self.program = program
        self.revision_checks = {} if "revision_check" in program else None
        self.image = image
        self.name = "finscope-strategy-" + uuid.uuid4().hex
        self.process = None
        self.last = {}
        self.sdk_version = sdk_version
        self.features = {} if sdk_version >= 2 else None

    def __enter__(self):
        cmd = [
            "docker",
            "run",
            "--rm",
            "--pull",
            "never",
            "-i",
            "--name",
            self.name,
            "--network",
            "none",
            "--read-only",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--user",
            "65534:65534",
            "--cpus",
            "1",
            "--memory",
            "160m",
            "--memory-swap",
            "160m",
            "--pids-limit",
            "12",
            "--log-driver",
            "none",
            self.image,
            "python",
            "-I",
            "-B",
            "-u",
            "-c",
            GUEST,
        ]
        self.process = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
        )
        os.set_blocking(self.process.stdin.fileno(), False)
        os.set_blocking(self.process.stdout.fileno(), False)
        try:
            self.send(self.program)
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *_):
        self.process.stdin.close()
        try:
            status = self.process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            self.process.kill()
            status = self.process.wait()
        finally:
            self.process.stdout.close()
        # docker run --rm deletes a normally exited guest. Only a lost CLI needs recovery.
        if status:
            self._remove_container()

    def _remove_container(self):
        for attempt in (1, 2):
            try:
                result = subprocess.run(
                    ["docker", "rm", "-f", self.name], capture_output=True, timeout=3,
                )
                if result.returncode == 0 or b"No such container" in result.stderr:
                    return
                reason = result.returncode
            except (subprocess.TimeoutExpired, OSError) as exc:
                reason = type(exc).__name__
            logging.getLogger(__name__).warning(
                "Strategy cleanup failed container=%s attempt=%d reason=%s", self.name, attempt, reason
            )

    def send(self, obj):
        data = memoryview(
            (json.dumps(obj, allow_nan=False, separators=(",", ":")) + "\n").encode()
        )
        deadline = time.monotonic() + 10
        with selectors.DefaultSelector() as selector:
            selector.register(self.process.stdin, selectors.EVENT_WRITE)
            while data:
                if (
                    not selector.select(max(0, deadline - time.monotonic()))
                    or time.monotonic() > deadline
                ):
                    raise ValueError("策略输入超时")
                data = data[os.write(self.process.stdin.fileno(), data[:4096]) :]

    def account_context(self, book, end):
        if self.features is None:
            return {}
        return dict(session="MORNING" if end.hour < 12 else "AFTERNOON",
                    positionDetails=position_details(book, end),
                    costs=dict(commissionRate=COMMISSION_RATE, minimumCommissionCny=MIN_COMMISSION,
                               sellTaxRate=SELL_TAX, slippageRate=SLIPPAGE))

    def bar_features(self, code, bar):
        if self.features is None:
            return {}
        if hasattr(bar, "multiTimeframe"):
            result = {"multiTimeframe": bar.multiTimeframe}
            if self.sdk_version >= 3:
                result["completedBars"] = bar.completedBars
            return result
        if code not in self.features:
            self.features[code] = (Timeframes(candles=self.sdk_version >= 3), {})
        state, recent = self.features[code]
        at = bar.observed_at
        if at not in recent:
            recent[at] = {"multiTimeframe": state.update(at, bar)}
            if state.candles is not None:
                recent[at]["completedBars"] = state.candles.copy()
            if len(recent) > 49:
                del recent[next(iter(recent))]
        return recent[at]

    def decide(self, histories, book, end, equity):
        bars = {
            c: [
                dict(
                    at=b.observed_at.isoformat(),
                    **self.bar_features(c, b),
                    **({"dailyWindow": getattr(b, "dailyWindow", ())} if self.sdk_version >= 4 and b.observed_at == end else {}),
                    **({"researchFacts": getattr(b, "researchFacts", {})}
                       if self.sdk_version == 5 and b.observed_at == end else {}),
                    open=b.open,
                    high=b.high,
                    low=b.low,
                    close=b.close,
                    amount=b.amount,
                    **({"exDate": True} if getattr(b, "actions", []) and not getattr(b, "windowClipped", False) else {}),
                    volume=None if getattr(b, "estimated_volume", False) else b.volume,
                )
                for b in series
                if c not in self.last or b.observed_at > self.last[c]
            ]
            for c, series in histories.items()
        }
        self.last = {c: series[-1].observed_at for c, series in histories.items()}
        reply = self.exchange(
            dict(
                **({"selectionBase": book.get("selectionBase", [])} if self.sdk_version == 4 else {}),
                _factorReport=self.collect_factors,
                _estimateCosts=self.sdk_version >= 3,
                at=end.isoformat(),
                bars=bars,
                **self.account_context(book, end),
                equity=equity,
                cash=book["cash"],
                positions={
                    c: sum(q for _, q in p["lots"])
                    for c, p in book["positions"].items()
                },
                state=book.get("strategyState", {}),
            )
        )
        if self.collect_factors:
            self.read_factors(reply, histories)
        return self.apply_decision(reply, histories, book)

    def exchange(self, request):
        self.send(request)
        deadline = time.monotonic() + 10
        raw = bytearray()
        if request.get("_crossSection") and request.get("capital") is not None:
            response_limit = 1_048_576
        else:
            response_limit = DAILY_RESPONSE_BYTES if self.sdk_version == 5 else 65536
        with selectors.DefaultSelector() as selector:
            selector.register(self.process.stdout, selectors.EVENT_READ)
            while not raw.endswith(b"\n"):
                if time.monotonic() > deadline or not selector.select(
                    max(0, deadline - time.monotonic())
                ):
                    raise ValueError("策略计算超时")
                chunk = os.read(self.process.stdout.fileno(), 8192)
                if not chunk or len(raw) + len(chunk) > response_limit:
                    raise ValueError("策略退出或输出过大")
                raw.extend(chunk)
        reply = json.loads(raw)
        if "error" in reply:
            raise ValueError(str(reply["error"])[:1600])
        return reply

    def decide_cross_section(self, rows, day, *, control=False, capital=None, portfolio=None):
        context = dict(_crossSection=True, day=day, rows=rows, control=control, capital=capital)
        if portfolio is not None:
            context.update(portfolio)
        trace = getattr(self, "revision_checks", None)
        if trace is not None:
            context["_revisionProbe"] = True
        reply = self.exchange(context)
        weights = reply["result"]
        held = (portfolio or {}).get("positionDetails", {})
        if trace is not None and not control:
            checks = reply.get("checks")
            valid = (isinstance(checks, dict) and checks.keys() <= rows.keys() | held.keys() | {"*"}
                     and ("*" not in checks or len(checks) == 1)
                     and all(value is None or type(value) is bool for value in checks.values()))
            trace[day] = checks if valid else None
        if portfolio is not None and isinstance(weights, dict) and "ranked" in weights:
            plan = RankedTargets.model_validate(weights)
            if not set(plan.ranked) <= rows.keys() | held.keys():
                raise ValueError("组合候选排名只能使用本次可见股票和已有持仓")
            return plan
        if weights is not None and (
            not isinstance(weights, dict) or (capital is None and len(weights) > 40)
            or not weights.keys() <= (rows.keys() | held.keys())
            or any(type(w) not in (int, float) or not 0 < w <= 1 for w in weights.values())
            or sum(weights.values()) > 1.00000001
            or any(weights[code] > held[code]["weight"] + 1e-10 for code in weights.keys() - rows.keys())
        ):
            raise ValueError("日频权重须为正数且合计不超过 100%，池外持仓只能保留或减仓")
        return weights

    def read_factors(self, reply, histories):
        values = reply.get("factors")
        if not isinstance(values, dict) or not 1 <= len(values) <= 4:
            raise ValueError("factors(bars) 须返回一至四个命名因子")
        for name, scores in values.items():
            if (
                not name.strip()
                or len(name) > 80
                or not isinstance(scores, dict)
                or not scores.keys() <= histories.keys()
            ):
                raise ValueError("因子名称或标的无效")
            if not all(
                type(v) in (int, float) and abs(v) <= 1e100 and math.isfinite(v)
                for v in scores.values()
            ):
                raise ValueError("独立因子须返回有限数字，缺失标的可省略")
        if self.factor_names is not None and self.factor_names != values.keys():
            raise ValueError("同一版本的因子名称须保持一致")
        self.factor_names = set(values)
        self.factor_values = values

    def apply_decision(self, reply, histories, book):
        result = reply["result"]
        if not isinstance(result, dict) or not {"weights", "scores"}.issubset(result):
            raise ValueError("decide(ctx) 须返回含 weights 与 scores 的对象")
        weights, scores, state = (
            result["weights"],
            result["scores"],
            result.get("state", {}),
        )
        for values in [weights, scores]:
            if not isinstance(values, dict) or not values.keys() <= histories.keys():
                raise ValueError("weights 和 scores 只能包含当前可用标的")
            if not all(
                type(x) in (float, int) and abs(x) <= 1e100 and math.isfinite(x)
                for x in values.values()
            ):
                raise ValueError("权重与得分必须是有限数字")
        if (
            not weights.keys() <= scores.keys()
            or any(w < 0 for w in weights.values())
            or sum(weights.values()) > 1.00000001
        ):
            raise ValueError("目标仓位缺少得分、做空或总权重超过100%")
        state_limit = DAILY_STATE_BYTES if self.sdk_version == 5 else 8192
        if not isinstance(state, dict) or len(json.dumps(state, allow_nan=False)) > state_limit:
            raise ValueError(f"state 必须为不超过 {state_limit // 1024} KiB 的 JSON 对象")
        reasons = result.get("reasons", {}) if self.sdk_version >= 3 else {}
        if (not isinstance(reasons, dict) or not reasons.keys() <= weights.keys()
                or any(not isinstance(v, str) or not 0 < len(v) <= 400 for v in reasons.values())):
            raise ValueError("调仓理由须对应目标仓位，每项最多 400 字")
        if reasons:
            book["signalReasons"] = reasons
        book["strategyState"] = state
        return weights, scores
