from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import logging

from finscope_market_data.overnight import holding_direction
from finscope_market_data.overnight.engine import predict, settle

logger = logging.getLogger(__name__)


def needs_settlement(report):
    outcome = report.get('outcome') or {}
    direction_pending = (report.get('closeDirection', {}).get('upProbability') is not None
                         and outcome.get('closeDirection', {}).get('status') != 'SETTLED')
    return outcome.get('status') != 'SETTLED' or direction_pending


class OvernightService:
    def __init__(self, store, provider, clock=None, joint=None, daily_inputs=None):
        self.store = store
        self.provider = provider
        self.clock = clock or (lambda: datetime.now(ZoneInfo('Asia/Shanghai')).replace(tzinfo=None))
        self.joint = joint
        self.daily_inputs = daily_inputs

    def generate(self, request, freeze_all=False, settle_cached=True, cohort='CUSTOM'):
        now = self.clock()
        cutoff = datetime.fromisoformat(f'{request.signal_date}T{request.cutoff}:00')
        warnings = []
        source = self.provider.source
        acquisition = {'status': 'NOT_REQUESTED'}
        if now >= cutoff:
            try:
                fetched = self.provider.fetch(request.instrument_code, now)
                self.store.save_bars(request.instrument_code, fetched)
                source = getattr(fetched, 'source', source)
                acquisition = {'status': 'AVAILABLE', 'source': source, 'receivedAt': self.clock().isoformat(),
                    'dataThrough': max((bar.ended_at.isoformat() for bar in fetched), default=None),
                    'fallbackReasons': getattr(fetched, 'failures', [])}
            except Exception as error:
                acquisition = {'status': 'UNAVAILABLE', 'code': getattr(error, 'error_type', type(error).__name__)}
                warnings.append(f"分钟源不可用：{acquisition['code']}；仅使用已有分钟缓存")
        bars = self.store.bars(request.instrument_code, min(cutoff, now))
        daily = None
        if self.daily_inputs and now >= cutoff:
            # After close the ledger job may know a completed daily bar published after 15:00.
            as_of = now if request.mode == 'AFTER_CLOSE_HOLDING' and now.date() == request.signal_date else cutoff
            try:
                daily = self.daily_inputs.load(request, as_of)
            except Exception:
                logger.exception('Daily inputs unavailable for %s', request.instrument_code)
                daily = ({'status': 'DAILY_SOURCE_UNAVAILABLE', 'day': None}, None)
        report = predict(request, bars, now, daily)
        if self.joint is not None or cohort != 'CUSTOM':
            report['jointResearch'] = {'cohort': cohort}
        if self.joint is not None:
            joint_report = deepcopy(report)
            try:
                self.joint.attach(joint_report, request, bars)
                report = joint_report
            except Exception as error:
                logger.exception('Shared overnight prediction failed for %s', request.instrument_code)
                warnings.append(f'联合模型暂不可用：{type(error).__name__}；保留本地判断')
                report['jointResearch'] = {**joint_report.get('jointResearch', {}),
                    'status': 'FAILED', 'reason': '联合推断失败，等待后台恢复'}
        if daily:
            report.setdefault('jointResearch', {})['dailyInputs'] = {**daily[0], 'asOf': as_of.isoformat(),
                'protocol': 'overnight-minute-daily-ridge-v1'}
        completed = self.clock()
        report['generatedAt'] = completed.isoformat()
        if request.mode == 'TAIL_ENTRY' and completed >= cutoff + timedelta(minutes=5):
            report['evidenceKind'] = 'RETROSPECTIVE'
        if request.mode == 'AFTER_CLOSE_HOLDING' and completed.date() != request.signal_date:
            report['evidenceKind'] = 'RETROSPECTIVE'
        if request.mode == 'AFTER_CLOSE_HOLDING' and cohort == 'AUTOMATIC':
            try:
                shadow = holding_direction.predict(report)
                if shadow:
                    report[holding_direction.KEY] = shadow
            except (KeyError, TypeError, ValueError, ArithmeticError):
                logger.exception('Holding comparison unavailable for %s', request.instrument_code)
                warnings.append('收盘预期方向对照不可用，保留原预测')
        report['sourceCode'] = source
        report['acquisition'] = acquisition
        history = self.store.history_import(request.instrument_code)
        if history:
            report['sourceCode'] += '+' + history['sourceCode']
            report['warnings'].append('包含事后获取的未复权分钟历史；历史重放不等于当时已留档的真实预测。')
            if history.get('minuteDifferenceCount', 0):
                report['warnings'].append('来源的分钟聚合存在差异；已核对开收盘价格和完整日成交额，按日期分源使用。')
            if not history.get('verifiedCompleteDays', 0):
                report['warnings'].append('暂无完整重叠日可核验跨源一致性；历史补数只供研究。')
        report['warnings'].extend(warnings)
        if report['status'] == 'WATCH' or freeze_all or report.get('closeDirection', {}).get('upProbability') is not None:
            report = self.store.freeze(request, report, [b.model_dump(mode='json', exclude={'volume'}) for b in bars])
        if settle_cached:
            self._settle_cached(now)
        return report

    def prewarm(self, codes):
        def acquire(code):
            try:
                fetched = self.provider.fetch(code, self.clock())
                self.store.save_bars(code, fetched)
                return {'instrumentCode': code, 'status': 'AVAILABLE',
                        'source': getattr(fetched, 'source', self.provider.source)}
            except Exception as error:
                return {'instrumentCode': code, 'status': 'UNAVAILABLE',
                        'code': getattr(error, 'error_type', type(error).__name__)}
        with ThreadPoolExecutor(max_workers=3) as pool:
            return list(pool.map(acquire, codes))

    def _settle_cached(self, now):
        for report in self.store.iter_history():
            if not needs_settlement(report):
                continue
            bars = self.store.bars(report['instrumentCode'], now)
            result = settle(report, bars, now)
            self.store.outcome(report['id'], now, result)

    def refresh_outcomes(self, *, on_fresh=None):
        now = self.clock()
        pending = [r for r in self.store.iter_history() if needs_settlement(r)]
        pending.sort(key=lambda r: (r.get('outcome') or {}).get('quoteRefreshAt', ''))
        self.refresh_reports(pending, now, on_fresh=on_fresh)
        return self.store.history()

    def refresh_reports(self, pending, now, *, on_fresh=None):
        codes = list(dict.fromkeys(r['instrumentCode'] for r in pending))[:3]
        if not codes:
            return {}
        failures, fresh = {}, {}
        # The scheduler and manual refresh share the same three-stock request limit.
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = {code: pool.submit(self.provider.fetch, code, now) for code in codes}
            for code, future in futures.items():
                try:
                    batch = future.result()
                    self.store.save_bars(code, batch)
                    fresh[code] = batch
                except Exception as error:
                    failures[code] = f'到期行情更新失败：{type(error).__name__}；结算仅使用已有缓存'
        observed = self.clock()
        # A regular refresh can get the first valid bar during the priority queue's retry delay.
        # Keep the original response separate from prices subsequently read from the settlement cache.
        if fresh and on_fresh is not None:
            try:
                on_fresh(now, fresh)
            except Exception:
                logger.exception('Failed to record fresh opening prices, continuing trade settlement')
        prices = {code: self.store.bars(code, now) for code in codes}
        for report in pending:
            code = report['instrumentCode']
            if code not in codes:
                continue
            result = settle(report, prices[code], now)
            result['quoteRefreshAt'] = now.isoformat()
            result['warnings'] = [failures[code]] if code in failures else []
            self.store.outcome(report['id'], observed, result)
        return fresh
