import asyncio
import hashlib
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from threading import Lock
from time import monotonic
from datetime import datetime, timedelta

from finscope_market_data.forecast.trading_calendar import next_session
from finscope_market_data.overnight import morning_market_forward, morning_rank_forward
from finscope_market_data.overnight.automation_models import AutomationContext
from finscope_market_data.overnight.automation_store import AutomationStore
from finscope_market_data.overnight.quant_factors import factor_context, rank_window, visible_window
from finscope_market_data.overnight.quant_factor_evaluation import evaluate_windows
from finscope_market_data.overnight.horizon_forecasts import projections
from finscope_market_data.overnight.source_comparison import comparison, compose, enrich_archived, nominations, on_time, source_history
from finscope_market_data.overnight.models import OvernightRequest
from finscope_market_data.overnight.opening_window import OpeningWindow
from finscope_market_data.overnight.scanner import MAX_QUOTE_AGE
from finscope_market_data.overnight.pool_audit import dashboard as pool_dashboard
from finscope_market_data.overnight.pool_risk_job import prepare as prepare_pool_risk
from finscope_market_data.overnight.pool_risk_review import today as current_pool_risk
from finscope_market_data.overnight.pool_trial import freeze as freeze_pool_trial
from finscope_market_data.overnight.direction_blend import experts
from finscope_market_data.overnight.v2_ranking import forward_study
from finscope_market_data.overnight.v2_evaluation import dashboard, selection_board
from finscope_market_data.overnight.history_backfill import DESIRED_DAYS
from finscope_market_data.providers.base import ProviderError

logger = logging.getLogger(__name__)
SLOTS = (('14:20', '14:30'), ('14:40', '14:45'))
MAX_EVALUATION_CANDIDATES = 18
POLL_SECONDS = 20
# The fallback can still revise a 14:30 / 14:45 bar carrying the correct end timestamp.
TAIL_QUOTE_DELAY = timedelta(seconds=20)


def _poll_delay(now):
    if '09:34:40' <= now.strftime('%H:%M:%S') < '09:40:00':
        return min(3, POLL_SECONDS)
    if now.strftime('%H:%M') in {slot for _, slot in SLOTS}:
        remaining = now.replace(second=0, microsecond=0) + TAIL_QUOTE_DELAY - now
        if remaining > timedelta(0):
            return min(remaining.total_seconds(), POLL_SECONDS)
    return POLL_SECONDS


class OvernightAutomation:
    def __init__(self, service, scanner, factor_directory=None):
        self.service = service
        self.scanner = scanner
        self.store = AutomationStore(service.store)
        self.opening = OpeningWindow(service, self.store)
        self.clock = service.clock
        self._tick_lock = Lock()
        self._last_error = None
        self.factor_directory = factor_directory
        self._evaluation_lock = Lock()
        self._pool_lock = Lock()
        self._pool_cache = None
        self._evaluation = None
        self._evaluation_through = None
        self._evaluated_at = 0.

    def sync_context(self, context: AutomationContext):
        value = {**context.model_dump(mode='json', by_alias=True), 'receivedAt': self.clock().isoformat()}
        self.store.put('context', value)
        return {'receivedAt': value['receivedAt']}

    def status(self, *, summary=False, performance=False, include_pool=True):
        now = self.clock()
        context = self.store.get('context') or AutomationContext().model_dump(mode='json', by_alias=True)
        received = context.get('receivedAt')
        fresh = bool(received and 0 <= (now - datetime.fromisoformat(received)).total_seconds() <= 180)
        next_day = next_session(now.date() - timedelta(days=1))
        next_tail = None
        for _, slot in SLOTS:
            if next_day == now.date() and now < datetime.fromisoformat(f'{next_day}T{slot}'):
                next_tail = f'{next_day}T{slot}:00'
                break
        if not next_tail and next_day:
            next_day = next_session(now.date())
            next_tail = f'{next_day}T14:30:00' if next_day else None
        holding_status = 'WAITING_CLOSE'
        if not fresh:
            holding_status = 'WAITING_LEDGER'
        elif not context['positions']:
            holding_status = 'EMPTY'
        elif now.hour >= 18:
            holding_status = 'WINDOW_CLOSED'
        elif now.strftime('%H:%M') >= '15:10':
            holding_status = 'ACTIVE'
        # The performance panel reads forecasts independently of the live jobs and backfill report.
        jobs = self.store.jobs() if summary or not performance else []
        if summary:
            # Each mode can have a different latest session, particularly before the close.
            latest_by_mode = {}
            for job in jobs:
                mode, day = job.get('mode'), job.get('signalDate', '')
                latest_by_mode[mode] = max(day, latest_by_mode.get(mode, ''))
            jobs = [job for job in jobs if job.get('signalDate', '') == latest_by_mode[job.get('mode')]]
        state = {'enabled': context['enabled'], 'candidateLimit': context['candidateLimit'],
            'serverTime': now.isoformat(), 'calendarAvailable': next_day is not None,
            'tradingDay': next_session(now.date() - timedelta(days=1)) == now.date(),
            'nextTailAt': next_tail, 'ledgerReceivedAt': received, 'ledgerFresh': fresh,
            'positionCount': len(context['positions']), 'holdingStatus': holding_status,
            'heartbeat': self.store.get('heartbeat'),
            'jobs': [{k: v for k, v in job.items() if k not in ('token', 'observations')} for job in jobs]}
        if self._last_error and state['heartbeat']:
            state['heartbeat']['error'] = self._last_error
        if summary and self.factor_directory is not None:
            for raw, job in zip(jobs, state['jobs'], strict=True):
                if raw.get('phase') == 'DISCOVER' and raw.get('poolTrial'):
                    try:
                        risk = current_pool_risk(self.store, raw, now)
                        if risk:
                            job['poolRisk'] = risk
                    except Exception:
                        logger.exception('Could not verify the live pool trial for %s', raw.get('key'))
                comparison = visible_window(self.factor_directory, job)
                if comparison is not None:
                    job['quantFactors'] = comparison
                self._source_view(job, jobs)
                if job.get('sourceStudy') and job.get('shadowStudy'):
                    try:
                        board = selection_board(self.service.store, job, now)
                        if board:
                            job['selectionBoard'] = board
                    except (OSError, ValueError, AttributeError, KeyError, TypeError) as error:
                        logger.exception('Could not verify tail selection for %s', job.get('key'))
                        job['selectionError'] = type(error).__name__
        if not summary:
            state['joint'] = self.service.joint.status(now) if getattr(self.service, 'joint', None) is not None else None
            state['history'] = {} if performance else {
                'archive': self.service.store.archive_summary(), 'desiredDays': DESIRED_DAYS,
                'coverage': self.service.store.coverage(now)[:200],
                'jobs': [{k: v for k, v in job.items() if k != 'token'} for job in self.store.jobs(history=True)]}
            if self.factor_directory is not None:
                state['history']['quantFactorComparison'] = self._comparison(now, include_pool=not performance or include_pool)
        return state

    def _comparison(self, now, *, include_pool):
        report, through = self._rankings(now)
        directories = self._package_directories()
        if not directories:
            return report
        if not include_pool:
            return {**report, 'poolAuditDeferred': True}
        # A slow scan of market-wide packages must not block a request for the rankings alone.
        with self._pool_lock:
            if self._pool_cache and self._pool_cache[0] is report:
                return self._pool_cache[1]
            try:
                result = {**report, 'poolAudit': pool_dashboard(self.service.store, directories, through)}
            except Exception as error:
                logger.exception('Could not review the original overnight candidate pool')
                result = {**report, 'poolAuditError': type(error).__name__}
            self._pool_cache = report, result
            return result

    def _rankings(self, now):
        with self._evaluation_lock:
            through = self._evaluation_through
            if (through is not None and through.date() == now.date() and through <= now < through + timedelta(seconds=60)
                    and monotonic() - self._evaluated_at < 60):
                return self._evaluation, through
            report = evaluate_windows(self.factor_directory, self.service.store, now)
            report['sourceHistory'] = source_history(self.service.store, now)
            try:
                report['shadow'] = dashboard(self.service.store, now)
            except Exception as error:
                logger.exception('Could not summarize overnight shadow research')
                report['shadowError'] = type(error).__name__
            self._evaluation = report
            self._evaluation_through = now
            self._evaluated_at = monotonic()
            return report, now

    @lru_cache(maxsize=128)
    def _archived_daily(self, code, mode, decision):
        request = OvernightRequest.model_construct(instrument_code=code, mode=mode, signal_date=decision.date())
        values, _ = self.service.daily_inputs.load(request, decision)
        return {**values, 'origin': 'REPLAY'}

    def _source_view(self, job, jobs):
        if job.get('phase') != 'PREDICT' or not job.get('results'):
            return
        decision = datetime.fromisoformat(f"{job['signalDate']}T{job['cutoff']}")
        holding = job['mode'] == 'AFTER_CLOSE_HOLDING'
        if not holding and not on_time(job, decision, 'baseCompletedAt' if job.get('baseCompletedAt') else 'finishedAt'):
            return
        results = job['results']
        with self.service.store.connect() as db:
            enrich_archived(db, results)
            if not holding:
                cohorts = job.get('sourceCohorts')
                origin = 'FORWARD' if cohorts is not None else 'REPLAY'
                if cohorts is not None and not on_time(job, decision):
                    origin = 'LATE'
                if cohorts is None:
                    scan = next((j for j in jobs if j['key'] == f"{job['signalDate']}|SCAN|{job['cutoff']}"), {})
                    cohorts = compose(job, nominations(self.factor_directory, decision), scan.get('observations', []))
                job['sourceStudy'] = comparison(cohorts, job.get('candidates', []),
                    results + job.get('extraResults', []), origin, db)
        if holding:
            decision = datetime.fromisoformat(job['startedAt'])
        if getattr(self.service, 'daily_inputs', None):
            for row in results:
                if row.get('reportId') and not row.get('dailyInputs'):
                    try:
                        row['dailyInputs'] = self._archived_daily(row['instrumentCode'], job['mode'], decision)
                    except Exception:
                        logger.exception('Could not reconstruct daily inputs for %s', row['instrumentCode'])

    def tick(self, queued_at=None):
        if not self._tick_lock.acquire(blocking=False):
            return
        started = monotonic()
        try:
            self._tick(queued_at)
            heartbeat = self.store.get('heartbeat') or {}
            self.store.put('heartbeat', {**heartbeat, 'lastFinishedAt': self.clock().isoformat(),
                                         'processedAt': heartbeat.get('lastTickAt'),
                                         'durationSeconds': round(monotonic() - started, 3)})
        finally:
            self._tick_lock.release()

    def _tick(self, queued_at):
        now = self.clock()
        old_heartbeat = self.store.get('heartbeat')
        previous = (old_heartbeat or {}).get('lastTickAt')
        processed = (old_heartbeat or {}).get('processedAt') or previous or now.isoformat()
        self.store.put('heartbeat', {'lastTickAt': now.isoformat(), 'previousTickAt': previous, 'processedAt': processed, 'error': None,
            'gapSeconds': max(0, (now - datetime.fromisoformat(previous)).total_seconds()) if previous else None,
            'queueDelaySeconds': max(0, (now - queued_at).total_seconds()) if queued_at else None})
        context = self.store.get('context') or AutomationContext().model_dump(mode='json', by_alias=True)
        if not context['enabled']:
            return
        for job in self.store.jobs():
            if job['status'] == 'RUNNING' and now - datetime.fromisoformat(job['startedAt']) >= timedelta(minutes=10):
                self.store.finish(job, now, status='FAILED', reason='任务租约到期；仅在原有效窗口内重试')
        # Materialize downtime once. The UI retains the latest 100 jobs, without inventing signals.
        last_processed = datetime.fromisoformat(processed)
        day = max(last_processed.date(), now.date() - timedelta(days=30))
        while day <= now.date():
            if next_session(day - timedelta(days=1)) == day:
                for prepare, cutoff in SLOTS:
                    self._tail(day, prepare, cutoff, context)
                if (last_processed < datetime.fromisoformat(f'{day}T18:00') <= now
                        and self.store.get('lastFreshLedgerDay') != str(day)):
                    self.store.miss_holding_window(day, now)
            day += timedelta(days=1)
        if next_session(now.date() - timedelta(days=1)) == now.date():
            self.opening.tick(self.clock())
            self._holdings(context)

    def _window_diagnostic(self, scan, now):
        heartbeat = self.store.get('heartbeat') or {}
        return {'scanStatus': scan.get('status') if scan else 'NOT_STARTED',
                'previousTickAt': heartbeat.get('previousTickAt'), 'detectedAt': now.isoformat(),
                'gapSeconds': heartbeat.get('gapSeconds'), 'queueDelaySeconds': heartbeat.get('queueDelaySeconds')}

    def _tail(self, day, prepare, cutoff, context):
        now = self.clock()
        cutoff_at = datetime.fromisoformat(f'{day}T{cutoff}')
        metadata = {'signalDate': str(day), 'cutoff': cutoff, 'mode': 'TAIL_ENTRY', 'phase': 'PREDICT'}
        key = f'{day}|TAIL|{cutoff}'
        if now >= cutoff_at + timedelta(minutes=5):
            existing = self.store.job(key)
            if existing and existing['status'] == 'RUNNING':
                self.store.finish(existing, now, status='INTERRUPTED', reason='运行超过尾盘有效窗口，未记作按时预测')
            if existing:
                return
            scan = self.store.job(f'{day}|SCAN|{cutoff}')
            diagnostic = self._window_diagnostic(scan, now)
            reason_code = 'PREDICTION_WINDOW_EXPIRED' if scan and scan.get('status') == 'COMPLETED' else 'SCAN_NOT_READY'
            self.store.miss(key, now, {**metadata, 'reasonCode': reason_code, 'windowDiagnostic': diagnostic})
            return
        if now < datetime.fromisoformat(f'{day}T{prepare}'):
            return
        scan_key = f'{day}|SCAN|{cutoff}'
        if now < cutoff_at:
            job = self.store.claim(scan_key, now, {**metadata, 'phase': 'DISCOVER'})
            if job:
                try:
                    # Evaluate a wider bounded pool before ordering by direction.
                    # Keep the original display preference and three-worker limit.
                    evaluation_limit = min(MAX_EVALUATION_CANDIDATES, context['candidateLimit'] * 3)
                    result = self.scanner.scan(now, evaluation_limit)
                    if result.get('observations') and result.get('candidates'):
                        try:
                            result['poolTrial'] = freeze_pool_trial(result, str(day), cutoff)
                        except (KeyError, TypeError, ValueError) as error:
                            logger.exception('Could not freeze the pool trial for %s', scan_key)
                            result['poolTrialError'] = type(error).__name__
                    completed = self.clock()
                    if completed >= cutoff_at:
                        self.store.finish(job, completed, status='MISSED', reason='候选扫描完成时已过决策时点')
                    else:
                        self.store.finish(job, completed, status='COMPLETED', snapshotAt=completed.isoformat(),
                                          evaluationLimit=evaluation_limit, displayLimit=context['candidateLimit'], **result)
                except Exception as error:
                    logger.exception('Candidate scan failed for %s', scan_key)
                    failed = self.clock()
                    details = {}
                    if isinstance(error, ProviderError):
                        details.update(errorType=error.error_type, retryable=error.retryable)
                        # Keep one attempt for a recovered feed, within the final quote freshness window.
                        retry_at = cutoff_at - timedelta(seconds=MAX_QUOTE_AGE)
                        if error.retryable and job['attempts'] == 2 and failed < retry_at:
                            details['retryAfter'] = retry_at.isoformat()
                    self.store.finish(job, failed, status='FAILED',
                                      reason=f'候选扫描失败：{type(error).__name__}', **details)
            scan = self.store.job(scan_key)
            if scan and scan['status'] == 'COMPLETED':
                self._prepare(scan, cutoff_at, metadata)
                prepare_pool_risk(self.store, self._package_directories(), scan, cutoff_at, self.clock)
            return
        quote_start = cutoff_at + TAIL_QUOTE_DELAY
        if now < quote_start:
            # Do not claim a lease while waiting. A restart can pick up the same sealed scan.
            scan = self.store.job(scan_key)
            if scan and scan['status'] == 'COMPLETED':
                return
        job = self.store.claim(key, now, {**metadata, 'quoteNotBefore': quote_start.isoformat()})
        if not job:
            return
        scan = self.store.job(scan_key)
        if not scan or scan['status'] != 'COMPLETED' or datetime.fromisoformat(scan['snapshotAt']) >= cutoff_at:
            self.store.finish(job, now, status='MISSED', reasonCode='SCAN_NOT_READY',
                              windowDiagnostic=self._window_diagnostic(scan, now),
                              reason='决策前没有有效候选快照；下个窗口自动再扫描')
            return
        requests = [OvernightRequest(instrument_code=row['instrumentCode'], signal_date=day,
            mode='TAIL_ENTRY', cutoff=cutoff, cost_bps=context['tailCostBps']) for row in scan['candidates']]
        extra = (scan.get('sourceCohorts') or {}).get('extra', [])
        checks = self._checks(scan, cutoff_at)
        def generate(request, cohort='AUTOMATIC'):
            if request.instrument_code in checks['excluded']:
                return {'instrumentCode': request.instrument_code, 'status': 'SKIPPED',
                        'reason': checks['excluded'][request.instrument_code]}
            return self._generate(request, cohort)

        with ThreadPoolExecutor(max_workers=3, thread_name_prefix='overnight-tail') as pool:
            results = list(pool.map(generate, requests))
            summary = prediction_summary(results)
            summary['quoteCheck'] = checks
            if self.factor_directory is not None:
                factors = factor_context(self.factor_directory, cutoff_at, [r.instrument_code for r in requests])
                comparison = rank_window(factors, scan['candidates'], results, 'FORWARD')
                summary['quantFactors'] = comparison
            base_completed = self.clock()
            summary['baseCompletedAt'] = base_completed.isoformat()
            extra_results = list(pool.map(lambda row: generate(OvernightRequest(
                instrument_code=row['instrumentCode'], signal_date=day, mode='TAIL_ENTRY', cutoff=cutoff,
                cost_bps=context['tailCostBps']), cohort='QUANT_POOL'), extra))
        if 'sourceCohorts' in scan:
            summary.update(sourceCohorts=scan['sourceCohorts'], extraResults=extra_results)
        if self.clock() < cutoff_at + timedelta(minutes=5):
            self._attach_study(summary, cutoff_at, scan['candidates'], results, context['tailCostBps'])
        finished = self.clock()
        if 'quantFactors' in summary and base_completed >= cutoff_at + timedelta(minutes=5):
            summary['quantFactors']['origin'] = 'LATE'
        self.store.finish(job, finished, **summary, candidates=scan['candidates'], results=results,
                          snapshotAt=scan['snapshotAt'], ranking=rank_candidates(results),
                          displayLimit=context['candidateLimit'])

    def _attach_study(self, summary, decision, candidates, results, cost):
        try:
            study = forward_study(self.service.store, decision, candidates, results, cost)
            if study:
                completed = self.clock()
                deadline = (decision.replace(hour=18) if decision.hour == 15
                            else decision + timedelta(minutes=5))
                summary['shadowStudy'] = {**study, 'computedAt': completed.isoformat(),
                                          'origin': 'FORWARD' if completed < deadline else 'LATE'}
        except Exception as error:
            logger.exception('Shadow ranking failed at %s', decision)
            summary['shadowError'] = type(error).__name__
        # The optional ranking has its own deadline. Never alter the original forecast timestamp.
        current = summary.get('shadowStudy')
        if current and 'morningPool' in current:
            try:
                rank = morning_rank_forward.capture(self.service.store, decision, current, self.clock)
                if rank:
                    current['morningRank'] = rank
            except Exception as error:
                logger.exception('Morning ranking comparison unavailable at %s', decision)
                current['morningRankError'] = type(error).__name__
            try:
                market = morning_market_forward.capture(
                    self.service.store, decision, current, self.clock, self._package_directories(), SLOTS)
                if market:
                    current['morningMarket'] = market
            except Exception as error:
                logger.exception('Morning market comparison unavailable at %s', decision)
                current['morningMarketError'] = type(error).__name__

    def _package_directories(self):
        return getattr(getattr(self.service, 'daily_inputs', None), 'directories', ())

    def _prepare(self, scan, decision, metadata):
        now = self.clock()
        remaining = (decision - now).total_seconds()
        candidates = scan['candidates'] + scan.get('sourceCohorts', {}).get('extra', [])
        if not candidates or remaining <= 15:
            return
        recheck = remaining <= 120
        if recheck and not hasattr(self.scanner, 'recheck'):
            return
        if not recheck and not hasattr(self.service, 'prewarm'):
            return
        suffix = 'CHECK' if recheck else now.strftime('%H:%M')
        if recheck and remaining <= 60:
            suffix = 'FINAL'
        key = f"{scan['signalDate']}|PREWARM|{scan['cutoff']}|{suffix}"
        job = self.store.claim(key, now, {**metadata, 'phase': 'PREWARM'})
        if not job:
            return
        try:
            if recheck:
                verified = self.scanner.recheck(candidates, decision)
                self.store.finish(job, self.clock(), status='COMPLETED', verified=verified)
            else:
                results = self.service.prewarm([row['instrumentCode'] for row in candidates])
                self.store.finish(job, self.clock(), status='COMPLETED', results=results)
        except Exception as error:
            logger.exception('Overnight preparation failed for %s', key)
            self.store.finish(job, self.clock(), status='FAILED', reason=type(error).__name__)

    def _checks(self, scan, decision):
        candidates = scan['candidates'] + scan.get('sourceCohorts', {}).get('extra', [])
        verified = {}
        check = {}
        for suffix in ('CHECK', 'FINAL'):
            attempt = self.store.job(f"{scan['signalDate']}|PREWARM|{scan['cutoff']}|{suffix}")
            if attempt and attempt.get('finishedAt') and attempt['finishedAt'] < decision.isoformat():
                check = attempt
                if attempt['status'] == 'COMPLETED':
                    verified.update(attempt['verified'])
        excluded = {}
        for row in candidates:
            code = row['instrumentCode']
            current = verified.get(code)
            if current and not current['broadEligible']:
                excluded[code] = '复核未通过流动性、涨跌幅或非一字行情要求'
            elif not current and scan.get('sourceCode'):
                at = row.get('quoteAt')
                if not at or not 0 < (decision - datetime.fromisoformat(at)).total_seconds() <= MAX_QUOTE_AGE:
                    excluded[code] = '决策前三分钟无有效报价'
        return {'verified': verified, 'excluded': excluded, 'maxAgeSeconds': MAX_QUOTE_AGE,
                'status': check.get('status', 'NOT_STARTED'), 'finishedAt': check.get('finishedAt')}

    def _generate(self, request, cohort='AUTOMATIC'):
        cutoff = datetime.fromisoformat(f'{request.signal_date}T{request.cutoff}')
        if request.mode == 'TAIL_ENTRY' and self.clock() >= cutoff + timedelta(minutes=5):
            return {'instrumentCode': request.instrument_code, 'status': 'MISSED', 'reason': '队列等待超过尾盘窗口'}
        try:
            # The independent settlement loop rotates old outcomes; do not rescan
            # every archive for every stock in the time-critical acquisition batch.
            report = self.service.generate(request, freeze_all=True, settle_cached=False, cohort=cohort)
            primary = next((target.get('joint') for target in report.get('targets', []) if target['target'] == '10:00'), None)
            direction = report.get('closeDirection') or {}
            return {'instrumentCode': request.instrument_code, 'status': report['status'],
                'reportId': report['id'], 'costBps': request.cost_bps, 'evidenceKind': report['evidenceKind'], 'warnings': report['warnings'],
                'joint': primary, 'directionExperts': experts(direction),
                'directionAvailable': direction.get('upProbability') is not None,
                'direction': {key: direction[key] for key in (
                    'protocol', 'target', 'status', 'reason', 'selectedModel', 'upProbability',
                    'assessmentStatus', 'validated', 'referenceAt', 'referencePrice') if key in direction},
                'projections': projections(report), 'dailyInputs': (report.get('jointResearch') or {}).get('dailyInputs'),
                'acquisition': report.get('acquisition')}
        except Exception as error:
            logger.exception('Overnight prediction failed for %s at %s', request.instrument_code, cutoff)
            return {'instrumentCode': request.instrument_code, 'status': 'FAILED',
                    'reason': f'研究失败：{type(error).__name__}'}

    def _holdings(self, context):
        now = self.clock()
        if now.hour < 15 or (now.hour == 15 and now.minute < 10) or now.hour >= 18:
            return
        received = context.get('receivedAt')
        if not received or not 0 <= (now - datetime.fromisoformat(received)).total_seconds() <= 180:
            return
        if self.store.get('lastFreshLedgerDay') != str(now.date()):
            self.store.put('lastFreshLedgerDay', str(now.date()))
        processed = 0
        for position in context['positions']:
            # A ledger revision has its own job, while unchanged reports remain immutable.
            identity = {**position, 'costBps': context['holdingCostBps']}
            digest = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:16]
            key = f'{now.date()}|HOLDING|{position["instrumentCode"]}|{digest}'
            job = self.store.claim(key, self.clock(), {'signalDate': str(now.date()), 'cutoff': '15:00',
                'mode': 'AFTER_CLOSE_HOLDING', 'phase': 'PREDICT', 'instrumentCode': position['instrumentCode'],
                'instrumentName': position.get('instrumentName'), 'ledgerReceivedAt': received})
            if not job:
                continue
            try:
                request = OvernightRequest(instrument_code=position['instrumentCode'], signal_date=now.date(),
                    mode='AFTER_CLOSE_HOLDING', cutoff='15:00', cost_bps=context['holdingCostBps'],
                    cost_basis=position['averageCost'], quantity=position['quantity'],
                    position_opened_on=position.get('openedOn'))
                result = self._generate(request)
                summary = prediction_summary([result])
                self._attach_study(summary, now.replace(hour=15, minute=0, second=0, microsecond=0),
                                   [], [result], request.cost_bps)
                if self.factor_directory is not None:
                    started = datetime.fromisoformat(job['startedAt'])
                    summary['quantFactors'] = factor_context(self.factor_directory, started,
                                                            [request.instrument_code], after_close=True)
                    summary['quantFactors']['origin'] = 'FORWARD'
                self.store.finish(job, self.clock(), **summary, results=[result])
            except ValueError:
                self.store.finish(job, self.clock(), status='SKIPPED', reason='持仓代码、成本或建仓日期不满足研究条件')
            processed += 1
            if processed >= 6:
                break

    async def run(self, stop):
        # Prediction windows must not queue behind default-executor backfills.
        # Await each tick before submitting another: one worker, no task backlog.
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix='overnight-scheduler') as executor:
            loop = asyncio.get_running_loop()
            while not stop.is_set():
                try:
                    await loop.run_in_executor(executor, self.tick, self.clock())
                    self._last_error = None
                except Exception as error:
                    self._last_error = type(error).__name__
                    # The database itself may be unavailable. Recovery must not depend on a write.
                    logger.exception('Automatic overnight research failed; next tick will retry')
                try:
                    await asyncio.wait_for(stop.wait(), timeout=_poll_delay(self.clock()))
                except TimeoutError:
                    pass


def rank_candidates(results):
    usable = [row for row in results if row.get('evidenceKind') == 'FORWARD'
              and (row.get('joint') or {}).get('status') == 'AVAILABLE']
    active = any(row['joint'].get('adopted') for row in usable)
    selected = [row for row in usable if row['joint']['qualified'] and (not active or row['joint'].get('adopted'))]
    selected.sort(key=lambda row: (-row['joint']['rankScore'], row['instrumentCode']))
    return {'status': 'ACTIVE' if active else 'SHADOW' if usable else 'WAITING_MODEL', 'target': '10:00',
            'opportunityStatus': 'QUALIFIED' if active and selected else 'NO_QUALIFIED' if active else 'RESEARCH_ONLY',
            'evaluatedCount': len(usable), 'candidates': [{**row['joint'], 'instrumentCode': row['instrumentCode'],
                'reportId': row['reportId']} for row in selected[:3]]}


def prediction_summary(results):
    available = sum(row.get('directionAvailable', False) and row.get('evidenceKind') == 'FORWARD' for row in results)
    status = 'EMPTY' if not results else 'COMPLETED' if available == len(results) else 'PARTIAL' if available else 'NO_PREDICTION'
    return {'status': status, 'predictionCount': available, 'attemptedCount': len(results),
            'reason': None if available == len(results) else '任务已执行，但部分或全部股票未生成有效次日涨跌预测'}
