"""Rebuild ex-post return observations at the original adjustment date."""
import asyncio
from copy import deepcopy
from datetime import date, datetime
from hashlib import sha256
import json
from math import isfinite
import re

from ..models import StockSymbol
from ..providers.daily_adjustment import DailyAdjustmentService
from ..providers.tdx_package import TdxDailyPackageService
from ..research_panel import stock_key
from . import cross_flow_snapshot, cross_revision, cross_trade_path
from .alpha_daily import save
from .cross_panel import CrossQuotes
from .cross_trial_tape import verified_action_windows
from .engine import SHANGHAI

FORMAT = "REVIEW_BASIS_V1"
CAPTURE = object()


def _affected(parent, row):
    """Use differences only to locate symbols. No archived return is an input to a price."""
    if (parent["validation"].get("mechanism") not in ("inflow", "migration", "reversal")
            or parent["validation"].get("flowSnapshot")):
        raise ValueError("仅支持未冻结完整输入快照的资金流与反转研究")
    if gaps := cross_revision.tape_gaps(row):
        raise cross_revision.IncompleteRevision(gaps)
    symbols = set()
    for phase in cross_revision.PHASES:
        original, replay = parent["execution"][phase], row["execution"][phase]
        cross_revision.verify_parent_ledger(original, replay, phase)
        review = replay["controlReview"]
        differences = _observations(parent, original["tradeReview"], review)
        for change in differences:
            item = review[change["section"]][change["index"]]
            if change["section"] == "trades":
                symbols.add(item["code"])
            elif change["field"] == "bought":
                symbols.update(item["buys"])
            elif change["field"] == "held":
                symbols.update(item["sales"])
            elif item.get("alternative"):
                symbols.add(item["alternative"])
    if any(not stock_key(code) for code in symbols):
        raise ValueError("复权核验证券代码无效")
    return sorted(symbols)


def _observations(parent, before, after):
    if parent["validation"]["mechanism"] == "reversal":
        return cross_flow_snapshot.observation_differences(before, after)
    return cross_flow_snapshot.check_review(before, after, legacy=True)


async def _capture(codes):
    service = DailyAdjustmentService()
    try:
        series = {}
        for code in codes:
            symbol = StockSymbol(market=stock_key(code)[:2], code=code)
            series[code] = [[str(day), factor] for day, factor in await service.factors(symbol)]
        return series
    finally:
        await service.aclose()


def _basis(root, ref, codes, recorded, parent_digest):
    folder = root / "strategy-trials" / "review-basis"
    header = dict(format=FORMAT, source=DailyAdjustmentService.source, recordedAt=recorded, parentDigest=parent_digest)
    if ref is CAPTURE:
        series = asyncio.run(_capture(codes))
        payload = dict(header, series=series, retrievedAt=datetime.now(SHANGHAI).isoformat())
        digest = cross_flow_snapshot.fingerprint(payload)
    else:
        if not isinstance(ref, str) or not re.fullmatch("[0-9a-f]{64}", ref):
            raise ValueError("复权核验摘要无效")
        digest = ref
        try:
            raw = (folder / (digest + ".json")).read_bytes()
        except FileNotFoundError as exc:
            raise ValueError("缺少已冻结的复权证据") from exc
        if sha256(raw).hexdigest() != digest:
            raise ValueError("已存复权证据内容变化")
        payload = json.loads(raw)
        if any(payload.get(k) != v for k, v in header.items()):
            raise ValueError("复权证据与原研究不一致")
    anchor = datetime.fromisoformat(recorded)
    retrieved = datetime.fromisoformat(payload["retrievedAt"])
    series = payload["series"]
    if (not anchor.tzinfo or not retrieved.tzinfo or not anchor <= retrieved <= datetime.now(SHANGHAI)
            or sorted(series) != codes):
        raise ValueError("复权证据日期或证券范围不符")
    for items in series.values():
        if not items:
            raise ValueError("复权系数缺失")
        previous = ""
        for day, factor in items:
            if (str(date.fromisoformat(day)) != day or not previous < day <= str(retrieved.astimezone(SHANGHAI).date())
                    or type(factor) not in (int, float) or not isfinite(factor) or factor <= 0):
                raise ValueError("复权系数无效或日期顺序错误")
            previous = day
    if ref is CAPTURE:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (digest + ".json")
        if not path.exists():
            save(path, payload)
        if sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("复权核验文件写入后校验失败")
    return digest, payload


def _factor(series, day):
    for effective, value in reversed(series):
        if effective <= day:
            return value
    raise ValueError(f"{day} 复权系数缺失")


class _ReviewPrices:
    """Exposed only to trade-path observations, after both accounts have completed execution."""

    def __init__(self, root, panel, basis, *, cash_basis=False):
        self.root = root
        self.cash_basis = cash_basis
        self.windows = {}
        self.panel = panel
        self.series = basis["series"]
        self.anchor = str(datetime.fromisoformat(basis["recordedAt"]).astimezone(SHANGHAI).date())
        self.daily = TdxDailyPackageService(root / "paper-cross-daily-packages", a_shares_only=True)
        self.evidence = {}

    def _cash_shift(self, code, day, prices, original):
        # Independent cash evidence must explain BOTH quoted prices. Do not infer it from the delta.
        events = {d for d, _ in self.series[code] if day < d <= self.anchor}
        if not events or self.series[code][-1][0] > self.anchor:
            return None
        if code not in self.windows:
            scope = (self.series[code][0][0], self.anchor)
            self.windows[code] = list(verified_action_windows(self.root, scope, code, include_exact=True))
        values = {}
        for record in self.windows[code]:
            for ex in events:
                if not record["fromDate"] <= ex <= record["throughDate"]:
                    continue
                if ex not in record["exDates"]:
                    return None
                for item in record.get("dividends", []):
                    if item["ex_date"] != ex:
                        continue
                    amount = item["dividend_per_share"]
                    if (item.get("source") != "BAOSTOCK_DIVIDEND_BEFORE_TAX" or item.get("per_share_bonus") != 0
                            or not isfinite(amount) or amount <= 0 or values.setdefault(ex, amount) != amount):
                        return None
        if values.keys() != events or [round(p - sum(values.values()), 6) for p in prices] != [round(p, 6) for p in original]:
            return None
        return values

    def _prices(self, day, code):
        key = day + "/" + code
        if key in self.evidence:
            return self.evidence[key]["rebased"]
        original = [self.panel.opening(day, code), self.panel.close(day, code)]
        if code not in self.series or original == [None, None]:
            return original
        if day > self.anchor:
            raise ValueError("观察日超出原研究登记日期")
        rows = [r for r in self.daily.read_cached(date.fromisoformat(day)) if r.symbol.cache_key == stock_key(code)]
        if len(rows) != 1 or rows[0].business_date.isoformat() != day or rows[0].volume <= 0:
            raise ValueError(f"{key} 缺少唯一有效的未复权日线")
        prices = [rows[0].open, rows[0].close]
        current = _factor(self.series[code], day)
        anchor = _factor(self.series[code], self.anchor)
        if any(not isfinite(p) or p <= 0 for p in prices):
            raise ValueError(f"{key} 未复权开收盘价无效")
        cash = None
        if [round(p / current, 6) for p in prices] != original:
            if self.cash_basis and all(p is not None for p in original):
                cash = self._cash_shift(code, day, prices, original)
            if not cash:
                raise ValueError(f"{key} 未复权开收盘价和复权系数无法复现当前行情")
        rebased = [round(p / (current / anchor), 6) for p in prices]
        self.evidence[key] = dict(raw=prices, adjusted=original, rebased=rebased, factor=current, anchorFactor=anchor)
        if cash:
            self.evidence[key]["verifiedCash"] = cash
        return rebased

    def opening(self, day, code):
        return self._prices(day, code)[0]

    def close(self, day, code):
        return self._prices(day, code)[1]


def _rebuild(review, days, panel):
    trades = deepcopy(review["trades"])
    switches = cross_trade_path.observations(trades, days, panel, {})
    return dict(review, trades=trades, switches=switches)


def reconcile(root, panel, parent, row, request, ref):
    """Apply the same basis to both arms, preserving originals until every phase matches exactly."""
    codes = _affected(parent, row)
    if not codes:
        if ref is not CAPTURE:
            raise ValueError("本次复验无复权差异，无法套用其他核验摘要")
        return
    digest, basis = _basis(root, ref, codes, parent["_recordedAt"], request["mechanismRevision"]["digest"])
    prices = _ReviewPrices(root, panel, basis, cash_basis=parent["validation"]["mechanism"] == "reversal")
    changes = {}
    execution = dict(row["execution"])
    for phase in cross_revision.PHASES:
        original = parent["execution"][phase]["tradeReview"]
        updated = dict(execution[phase])
        days = [d for d, *_ in updated["curve"]]
        for side in ("tradeReview", "controlReview"):
            review = updated[side]
            if _rebuild(review, days, panel) != review:
                raise ValueError(f"{phase} 原始事后观察记录不能独立复算")
            updated[side] = _rebuild(review, days, prices)
            if updated[side] != review:
                differences = _observations(parent, review, updated[side])
                changes[phase + "/" + side] = sorted(differences, key=lambda d: (d["section"], d["index"], d["field"]))
        if updated["controlReview"] != original:
            raise ValueError(f"{phase} 恢复复权基准后原主策略交易归因仍不一致")
        execution[phase] = updated
    cross_revision.verify_comparison(parent, dict(row, execution=execution))
    row["execution"] = execution
    row["validation"]["reviewBasis"] = dict(format=FORMAT, digest=digest, source=basis["source"],
                                             retrievedAt=basis["retrievedAt"], anchor=prices.anchor,
                                             codes=codes, prices=prices.evidence, changes=changes)


def review_quotes(store, row, request):
    """Only trades feed the ex-post baskets. Include both accounts, even the unaffected symbols."""
    keys = set()
    for phase in cross_revision.PHASES:
        sample = row["execution"][phase]
        for side in ("tradeReview", "controlReview"):
            for trade in sample[side]["trades"]:
                code = trade["code"]
                if not isinstance(code, str) or not (key := stock_key(code)):
                    raise ValueError("归因记录含无效证券代码")
                keys.add(key)
    return CrossQuotes(store, keys, request["researchStart"], request["researchDate"])


def verify_evidence(root, panel, parent, row, request):
    """Independently rederive the saved observations and their evidence before history registration."""
    evidence = row["validation"]["reviewBasis"]
    replay = dict(row, validation=dict(row["validation"]), execution=dict(row["execution"]))
    del replay["validation"]["reviewBasis"]
    for phase in cross_revision.PHASES:
        sample = dict(row["execution"][phase])
        days = [d for d, *_ in sample["curve"]]
        for side in ("tradeReview", "controlReview"):
            sample[side] = _rebuild(sample[side], days, panel)
        replay["execution"][phase] = sample
    reconcile(root, panel, parent, replay, request, evidence["digest"])
    if replay != row:
        raise ValueError("复权证据或事后观察在登记前发生变化")
