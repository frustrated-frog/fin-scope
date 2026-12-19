"""Attach frozen challengers and adopt only a qualified past-only forward protocol."""
from datetime import datetime
import logging

from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight import previous_pool
from finscope_market_data.overnight.engine import group_bars
from finscope_market_data.overnight.direction_dataset import PROTOCOL as DIRECTION_PROTOCOL, TARGET as DIRECTION_TARGET, direction_features
from finscope_market_data.overnight.direction_learning import direction_prediction
from finscope_market_data.overnight.joint_dataset import JointProfile, PROTOCOL, current_features
from finscope_market_data.overnight.joint_learning import prediction
from finscope_market_data.overnight.joint_store import OvernightJointStore
from finscope_market_data.overnight.universe import POOL_KEY
from finscope_market_data.overnight.context_store import OvernightContextStore
from finscope_market_data.overnight.context_research import attach_context_direction
from finscope_market_data.overnight.up_selection import attach_up_selection
from finscope_market_data.overnight.market_research import attach_market_direction
from finscope_market_data.overnight.tail_ranking_research import attach_tail_ranking
from finscope_market_data.overnight.fresh_research import attach_fresh_research
from finscope_market_data.overnight.index_history import KEY as INDEX_HISTORY_KEY
from finscope_market_data.overnight.production_direction import activate_direction, KEY as PRODUCTION_KEY
from finscope_market_data.overnight.training_inputs import REVISION as TRAINING_POLICY


logger = logging.getLogger(__name__)


class OvernightJointResearch:
    def __init__(self, store, meta, package_directories=()):
        self.package_directories = package_directories
        self.models = OvernightJointStore(store)
        self.meta = meta
        self.contexts = OvernightContextStore(store)

    def attach(self, report, request, bars):
        cutoff = datetime.fromisoformat(report['dataThrough'])
        profile = JointProfile(request.mode, request.cutoff, request.cost_bps)
        artifact = self.models.latest(profile.key, cutoff)
        cohort = (report.get('jointResearch') or {}).get('cohort', 'CUSTOM')
        report['jointResearch'] = {'protocol': PROTOCOL, 'status': 'WAITING_MODEL',
                                   'cohort': cohort, 'reason': '公共样本库积累中；后台自动训练后开始对照'}
        report['closeDirection'] = {'protocol': DIRECTION_PROTOCOL, 'target': DIRECTION_TARGET,
                                    'status': 'WAITING_MODEL', 'reason': '次日涨跌模型由后台自动训练，当前样本尚未就绪'}
        if not artifact or artifact['protocol'] != PROTOCOL:
            return
        research = report['jointResearch']
        research.update({'artifactId': artifact['id'], 'trainedAt': artifact['createdAt'],
                         'dataFingerprint': artifact['data']['fingerprint'],
                         'symbolCount': artifact['data']['symbolCount'], 'status': 'MISSING_CONTEXT',
                         'reason': '决策前分钟或前一交易日公共样本环境不足'})
        grouped = group_bars([bar for bar in bars if bar.ended_at <= cutoff])
        self.attach_direction(report, request, grouped, artifact)
        attach_context_direction(report, request, grouped, artifact, self.contexts, self.meta)
        attach_up_selection(report, grouped, request, artifact, self.contexts)
        attach_market_direction(report, request, grouped, artifact, self.contexts)
        try:
            attach_fresh_research(report, request, grouped, artifact, self.meta.get(INDEX_HISTORY_KEY) or {})
        except Exception:
            logger.exception('Fresh direction attachment failed; preserving main direction')
            report['closeDirection']['freshModels'] = []
        try:
            attach_tail_ranking(report, grouped, request, artifact, self.contexts)
        except Exception:
            logger.exception('Tail ranking attachment failed; preserving main direction')
            report['closeDirection']['tailRanking'] = {'status': 'UNAVAILABLE', 'validated': False,
                'reason': '独立排序暂不可用，主预测保留'}
        activate_direction(report, self.meta.get(PRODUCTION_KEY) or {})
        if not report['targets']:
            return
        previous = str(previous_session(request.signal_date))
        pool = artifact['context']
        if previous not in pool:
            supplement = previous_pool.fallback(self.meta, self.package_directories, cutoff, artifact.get('universeFingerprint'))
            if not supplement:
                return
            pool = {previous: supplement}
            research['contextSnapshot'] = supplement
        x = current_features(grouped, request.signal_date, request.cutoff, request.instrument_code, pool)
        if x is None:
            return
        monitor = self.meta.get('jointForward') or {}
        # A stored monitoring decision cannot travel backwards into historical replay.
        gates = {row['key']: row for row in monitor.get('groups', [])} if monitor.get('computedAt', '9999') < report['dataThrough'] else {}
        research.update({'status': 'SHADOW', 'reason': '联合模型与现有判断并行留档，等待真实前瞻验证',
                         'contextDate': previous})
        for target in report['targets']:
            fitted = artifact['targets'].get(target['target'])
            if not fitted:
                continue
            forecast = prediction(fitted['model'], x)
            gate = gates.get(f"{profile.key}|{target['target']}", {})
            adopted = bool(cohort == 'AUTOMATIC' and 'contextSnapshot' not in research
                           and gate.get('eligible') and target['status'] == 'WATCH'
                           and forecast['calibrationStatus'] == 'FITTED')
            target['joint'] = {**forecast, 'status': 'AVAILABLE', 'adopted': adopted,
                'artifactId': artifact['id'], 'protocol': PROTOCOL, 'forwardStatus': gate.get('status', 'ACCUMULATING'),
                'forwardDays': gate.get('dayCount', 0), 'incumbentProbability': target.get('upProbability'),
                'incumbentExpectedNetReturn': target.get('expectedNetReturn')}
            if 'contextSnapshot' in research:
                target['joint'].update(contextSource=previous_pool.SOURCE, forwardStatus='SUPPLEMENTAL_CONTEXT')
            if adopted:
                target.update({key: forecast[key] for key in ('upProbability', 'expectedNetReturn', 'lowerNetReturn', 'upperNetReturn')})
                target['probabilitySource'] = 'JOINT_MODEL'
                target['selectionReason'] = 'FORWARD_QUALIFIED'
                target['costBasisReturn'] = (report['referencePrice'] * (1 + forecast['expectedNetReturn'])
                    / request.cost_basis - 1) if request.cost_basis else None
                research.update({'status': 'ACTIVE', 'reason': '已通过固定前瞻对照；持续监控退化'})

    def attach_direction(self, report, request, grouped, artifact):
        fitted = artifact.get('closeDirection')
        if not fitted or fitted.get('protocol') != DIRECTION_PROTOCOL:
            return
        x = direction_features(grouped, request.signal_date, request.cutoff, request.instrument_code)
        if x is None:
            report['closeDirection'].update(status='MISSING_FEATURES', reason='截止时点及过去交易日分钟数据不足')
            return
        if report['jointResearch'].get('cohort') == 'AUTOMATIC':
            report['jointResearch']['continuationFeatures'] = x
        monitor = self.meta.get('closeDirectionForward') or {}
        key = f'{request.mode}|{request.cutoff}'
        compatible = (monitor.get('protocol') == DIRECTION_PROTOCOL and monitor.get('target') == DIRECTION_TARGET
                      and monitor.get('computedAt', '9999') < report['dataThrough'])
        gate = next((g for g in monitor.get('groups', []) if g['key'] == key), {}) if compatible else {}
        forecast = direction_prediction(fitted, x, gate.get('calibrationGate'))
        report['closeDirection'] = {**forecast, 'artifactId': artifact['id'], 'trainedAt': artifact['createdAt'],
            'trainingThrough': forecast['modelFitThrough'],
            'dataFingerprint': fitted['data']['fingerprint'], 'forwardDays': gate.get('dayCount', 0),
            'forwardStatus': gate.get('status', 'ACCUMULATING'),
            'validated': bool((report.get('jointResearch') or {}).get('cohort') == 'AUTOMATIC' and gate.get('eligible')),
            'referencePrice': grouped[request.signal_date][request.cutoff].close, 'referenceAt': report['dataThrough'],
            'reason': '预测次日收盘价是否高于本次判断时的参考价格；持平计入未上涨'}

    def status(self, now):
        universe = self.meta.get(POOL_KEY) or {}
        coverage = self.meta.get('jointCoverage') or {}
        return {'protocol': PROTOCOL, 'trainingPolicy': TRAINING_POLICY, 'poolSize': len(universe.get('members', [])),
                'targetSize': universe.get('targetSize', 120), 'readySymbols': coverage.get('readySymbols', 0),
                'minimumSymbols': coverage.get('minimumSymbols', 20), 'coverageAt': coverage.get('updatedAt'),
                'scope': universe.get('scope'), 'limitation': universe.get('limitation'),
                'models': self.models.summaries(now), 'forward': self.meta.get('jointForward'),
                'closeDirectionForward': self.meta.get('closeDirectionForward'),
                'contextDirectionForward': self.meta.get('contextDirectionForward'),
                'errorAudit': self.meta.get('errorAudit'),
                'weeklyDirectionAudit': self.meta.get('weeklyDirectionAudit'),
                'candidateForward': self.meta.get('candidateForward'),
                'productionDirection': self.meta.get(PRODUCTION_KEY),
                'marketForward': self.meta.get('marketForward'),
                'freshForward': self.meta.get('freshForward'),
                'selectionForward': self.meta.get('selectionForward'),
                'validationWorker': self.meta.get('validationWorker'),
                'contextSnapshots': self.contexts.recent(),
                'marketAblation': [value for cutoff in ('14:30', '14:45', '15:00')
                                   if (value := self.meta.get(f'marketAblation:{cutoff}'))],
                'jobs': [{k: v for k, v in row.items() if k != 'token'} for row in self.meta.jobs(limit=6, phase='JOINT')]}
