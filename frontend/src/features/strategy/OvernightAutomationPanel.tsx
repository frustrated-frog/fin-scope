import { useEffect, useState, type ReactNode } from 'react';
import { api } from '../../shared/api/client';
import type { OvernightAutomationState, OvernightMode, OvernightPosition, OvernightReport } from './overnightTypes';
import { OvernightHistoryStatus } from './OvernightHistoryStatus';
import { OvernightJointPanel, OvernightJointRanking } from './OvernightJointPanel';
import './OvernightAutomationPanel.css';
import { HoldingDistribution } from './OvernightDistribution';
import { percent, DailyReading, HorizonRanking, HorizonReadings, estimatedReturn } from './OvernightHorizons';
import { HoldingFactorContext, OvernightFactorRanking, OvernightFactorPerformance } from './OvernightQuantFactors';
import { ShadowPerformance, ShadowRanking } from './OvernightShadow';
import { LivePoolRisk } from './OvernightPoolRisk';
import { OvernightPoolAudit } from './OvernightPoolAudit';
import { OvernightSelectionCheck } from './OvernightSelectionCheck';
import { OvernightOpeningCheck } from './OvernightOpeningCheck';
import { SelectionTable, SelectionReading } from './OvernightSelection';
import { OvernightMatrix } from './OvernightMatrix';
import { OvernightSheet } from './OvernightSheet';
import { OvernightPerformance } from './OvernightPerformance';
import { directionBand, isBaselineDirection } from './overnightDirectionPresentation';

const states: Record<string, string> = {
  NO_PREDICTION: '未生成有效预测', COMPLETED: '执行完成', RUNNING: '正在处理', FAILED: '执行失败', MISSED: '错过窗口',
  PARTIAL: '部分完成', INTERRUPTED: '运行中断', EMPTY: '暂无合格候选', SKIPPED: '条件不满足',
  WATCH: '研究已冻结', INSUFFICIENT_DATA: '样本积累中', DATA_UNAVAILABLE: '分钟行情不足',
  CALENDAR_UNAVAILABLE: '日历未覆盖', BEFORE_CUTOFF: '等待决策时刻',
};
const formatTime = (value?: string) => value ? value.slice(0, 16).replace('T', ' ') : '待确认';

const automationUrl = '/api/quant/overnight/automation';
type AnalysisView = 'selection' | 'opening' | 'shadow' | 'direction' | 'pool' | 'factors';
type RankingView = 'board' | 'horizon' | 'direction' | 'factor' | 'shadow';
type PerformanceState = Pick<OvernightAutomationState, 'jobs' | 'joint'> & {
  history?: Pick<NonNullable<OvernightAutomationState['history']>, 'quantFactorComparison'>;
};

function useAutomationState<T extends Pick<OvernightAutomationState, 'jobs'> = OvernightAutomationState>(url?: string) {
  const [state, setState] = useState<T>();
  const [attempt, setAttempt] = useState(0);
  const [error, setError] = useState('');
  useEffect(() => {
    if (!url) {
      return;
    }
    let active = true;
    let pending = false;
    const requestUrl = url;
    async function load() {
      if (pending) {
        return;
      }
      pending = true;
      try {
        const value = await api<T>(requestUrl);
        if (!Array.isArray(value.jobs)) {
          throw new Error('请重启 Java 与 Python 服务以加载自动研究接口');
        }
        if (active) {
          setState(value);
          setError('');
        }
      } catch (reason) {
        if (active) {
          setError(reason instanceof Error ? reason.message : '自动运行状态读取失败');
        }
      } finally {
        pending = false;
      }
    }
    void load();
    const timer = window.setInterval(() => { void load(); }, 30000);
    return () => { active = false; window.clearInterval(timer); };
  }, [url, attempt]);
  function retry() {
    setError('');
    setAttempt(current => current + 1);
  }
  return { state, error, retry };
}

export function OvernightAutomationPanel({ mode, records, renderReport, positions = [], navigation, view = 'today', revision = 0 }: {
  navigation?: ReactNode; positions?: OvernightPosition[];
  view?: 'today' | 'performance' | 'history'; revision?: number;
  mode: OvernightMode; records: OvernightReport[]; renderReport: (report: OvernightReport) => ReactNode;
}) {
  const [tool, setTool] = useState<'runtime' | 'research'>();
  const [selected, setSelected] = useState<string>();
  const [archive, setArchive] = useState<OvernightReport>();
  const [analysis, setAnalysis] = useState<AnalysisView>('selection');
  const [chosenWindow, setChosenWindow] = useState('');
  const [rankingView, setRankingView] = useState<RankingView>('board');
  const [expanded, setExpanded] = useState(false);
  const { state, error } = useAutomationState(`${automationUrl}?summary=true`);
  const details = useAutomationState(tool ? automationUrl : undefined);
  const detailsNotice = details.error || (!details.state ? '正在读取研究统计…' : '');
  const performance = useAutomationState<PerformanceState>(
    view === 'performance' ? `${automationUrl}?performance=true&includePool=false` : undefined);
  const performanceNotice = performance.error || (!performance.state ? '正在读取研究统计…' : '');
  useEffect(() => {
    setSelected(undefined);
    setArchive(undefined);
    setAnalysis('selection');
  }, [mode, view]);
  const comparison = performance.state?.history?.quantFactorComparison;
  const tail = mode === 'TAIL_ENTRY';
  const canCompare = tail && !!(comparison?.shadow?.forward.selection?.groups.length
    || comparison?.shadow?.replay?.selection?.groups.length || comparison?.shadow?.forward.selectionError);
  const metric = analysis === 'selection' && !canCompare ? (comparison?.shadow ? 'shadow' : 'direction')
    : analysis === 'shadow' && !comparison?.shadow ? 'direction' : analysis;
  const deferredPool = comparison?.poolAuditDeferred && !comparison.poolAudit;
  const requestPool = view === 'performance' && tail && metric === 'pool' && deferredPool;
  const poolRequest = useAutomationState<PerformanceState>(requestPool ? `${automationUrl}?performance=true` : undefined);
  const audit = deferredPool ? poolRequest.state?.history?.quantFactorComparison : comparison;
  const poolError = deferredPool && poolRequest.error;
  const poolPending = deferredPool && !poolRequest.state && !poolError;
  const names = new Map(positions.map(p => [p.instrumentCode, p.instrumentName]));
  for (const job of state?.jobs ?? []) {
    for (const candidate of job.candidates ?? []) {
      if (candidate.instrumentName) {
        names.set(candidate.instrumentCode, candidate.instrumentName);
      }
    }
  }

  const jobs = state?.jobs.filter(job => job.mode === mode) ?? [];
  const days = jobs.map(job => job.signalDate).sort();
  const latestDay = days[days.length - 1];
  const latest = jobs.filter(job => job.signalDate === latestDay);
  const research = latest.filter(job => job.phase === 'PREDICT');
  const windows = [...new Set(research.map(job => job.cutoff))].sort();
  const activeWindow = windows.includes(chosenWindow) ? chosenWindow : windows[windows.length - 1];
  const pool = latest.find(job => job.phase === 'DISCOVER' && job.status === 'COMPLETED');
  const results = research.filter(job => job.cutoff === activeWindow)
    .flatMap(job => (job.results ?? []).map(result => ({ job, result,
      report: records.find(record => record.id === result.reportId) })))
    .map(row => {
      const direction = row.report?.closeDirection ?? row.result.direction;
      const score = direction?.target === 'NEXT_SESSION_CLOSE_VS_DECISION_PRICE'
        && !isBaselineDirection(direction) && row.result.evidenceKind !== 'RETROSPECTIVE'
        && row.report?.evidenceKind !== 'RETROSPECTIVE' ? direction.upProbability ?? -1 : -1;
      return { ...row, direction, score };
    });
  const directionRanked = new Set(results.filter(r => r.score >= 0).map(r => r.score)).size > 1;
  if (directionRanked || !tail) {
    results.sort((a, b) => b.score - a.score);
  }
  const displayLimit = research.find(job => job.cutoff === activeWindow)?.displayLimit ?? state?.candidateLimit ?? 6;
  const factorJob = mode === 'TAIL_ENTRY' ? research.find(job => job.cutoff === activeWindow && job.quantFactors?.rows) : undefined;
  const sourceJob = mode === 'TAIL_ENTRY' ? research.find(job => job.cutoff === activeWindow && job.sourceStudy) : undefined;
  const windowJob = research.find(job => job.cutoff === activeWindow && !job.key.includes('|RECOVERY|'));
  const shadowJob = mode === 'TAIL_ENTRY' && windowJob?.shadowStudy ? windowJob : undefined;
  const board = sourceJob?.selectionBoard;
  const available: Array<[RankingView, string]> = [];
  if (board) {
    available.push(['board', '次日 10:00 主榜']);
  }
  if (sourceJob) {
    available.push(['horizon', '分时收益排序']);
  }
  if (shadowJob) {
    available.push(['shadow', 'V2 排序研究']);
  }
  available.push(['direction', '原预测排序']);
  if (factorJob) {
    available.push(['factor', '量化因子对照']);
  }
  const activeRanking = available.some(([key]) => key === rankingView) ? rankingView
    : board ? 'board' : sourceJob ? 'horizon' : 'direction';
  const visibleResults = mode === 'TAIL_ENTRY' && !expanded ? results.slice(0, displayLimit) : results;
  useEffect(() => { setExpanded(false); }, [mode, activeWindow, latestDay]);
  const problem = latest.find(job => (!activeWindow || job.cutoff === activeWindow) && ['FAILED', 'MISSED', 'INTERRUPTED', 'SKIPPED', 'NO_PREDICTION'].includes(job.status));
  const heartbeatAge = state?.heartbeat ? Date.parse(`${state.serverTime}+08:00`) - Date.parse(`${state.heartbeat.lastTickAt}+08:00`) : Infinity;
  const running = state?.jobs.some(job => job.status === 'RUNNING');
  const healthy = !!state?.heartbeat && !state.heartbeat.error && (heartbeatAge < 120000 || (running && heartbeatAge < 600000));
  const headline = error ? '自动状态暂不可用' : !state ? '正在读取自动状态' : !state.enabled ? '自动研究已暂停'
    : !healthy ? '等待自动任务恢复' : '自动研究已开启';

  const extra = (sourceJob?.extraResults ?? []).map(result => ({ job: sourceJob!, result }));
  const selectedResult = [...results, ...extra].find(({ job, result }) => `${job.key}-${result.instrumentCode}` === selected);
  const dataThrough = results.map(({ result }) => records.find(item => item.id === result.reportId)?.dataThrough)
    .filter((value): value is string => !!value).sort().slice(-1)[0];

  return <section className="overnight-auto" aria-label="自动发现与持仓研判">
    <div className="overnight-command-bar">
      {navigation}
      <span className="overnight-auto-status" data-active={!!state?.enabled && healthy && !error}>{headline}</span>
      <div><button type="button" onClick={() => setTool('runtime')}>运行状态 ↗</button>
      <button type="button" onClick={() => setTool('research')}>模型研究 ↗</button></div>
    </div>
    {error && <p role="alert" className="overnight-auto-notice">{error}。连接恢复后自动刷新；下方保留上次读取的记录。</p>}
    {performanceNotice && view === 'performance' && <p role="status">{performanceNotice}
      {performance.error && <button type="button" onClick={performance.retry}>重新读取统计</button>}</p>}
    {view === 'history' ? null : view === 'performance' ? performance.state && <>
      <div className="on-studies" role="group" aria-label="检验项目">
        {canCompare && <button type="button" aria-pressed={metric === 'selection'} onClick={() => setAnalysis('selection')}>主榜检验</button>}
        {tail && comparison?.shadow && <button type="button" aria-pressed={metric === 'opening'}
          onClick={() => setAnalysis('opening')}>09:35 修正</button>}
        {comparison?.shadow && <button type="button" aria-pressed={metric === 'shadow'} onClick={() => setAnalysis('shadow')}>V2 预测检验</button>}
        <button type="button" aria-pressed={metric === 'direction'} onClick={() => setAnalysis('direction')}>方向与误差</button>
        {tail && (deferredPool || comparison?.poolAudit || comparison?.poolAuditError) &&
          <button type="button" aria-pressed={metric === 'pool'} onClick={() => setAnalysis('pool')}>候选池漏选</button>}
        {tail && comparison && <button type="button" aria-pressed={metric === 'factors'} onClick={() => setAnalysis('factors')}>量化池与因子</button>}
      </div>
      {comparison?.shadowError && <p role="alert">V2 统计暂不可用</p>}
      {metric === 'selection' && comparison?.shadow && <OvernightSelectionCheck data={comparison.shadow}
        cutoff={chosenWindow || activeWindow} onCutoffChange={setChosenWindow} />}
      {metric === 'opening' && tail && comparison?.shadow && <OvernightOpeningCheck data={comparison.shadow}
        cutoff={chosenWindow || activeWindow || '14:30'} onCutoffChange={setChosenWindow} />}
      {metric === 'shadow' && comparison && <ShadowPerformance data={comparison} mode={mode} />}
      {metric === 'pool' && tail && <>
        {poolError && <p role="alert">{poolError}
          <button type="button" onClick={poolRequest.retry}>重试候选池复盘</button></p>}
        {poolPending && <p role="status">正在核对候选池行情和漏选记录…</p>}
        {audit?.poolAudit && <OvernightPoolAudit data={audit.poolAudit} />}
        {!poolPending && !poolError && !audit?.poolAudit && <p role="alert">候选池统计读取失败，其他检验仍可查看。</p>}
      </>}
      {metric === 'factors' && tail && comparison && <OvernightFactorPerformance study={comparison} />}
      {metric === 'direction' && <OvernightPerformance state={performance.state.joint} mode={mode} revision={revision} />}
    </> : <>
    <div className="on-clock">
      <div className="on-next"><small>{tail ? '下一判断窗口' : '盘后研判窗口'}</small>
        <strong>{tail ? state?.nextTailAt?.slice(11, 16) ?? '—' : '15:10'}</strong>
        <span>{tail ? state?.nextTailAt?.slice(0, 10) ?? '等待日历' : '至 18:00'}</span></div>
      <div className="on-schedule" aria-label="交易日计划">
        {(tail ? [['14:20', '首轮扫描'], ['14:30', '首次研判'], ['14:40', '再次扫描'], ['14:45', '二次研判']]
          : [['15:00', '收盘定价'], ['15:10', '持仓研判'], ['18:00', '窗口结束']]).map(([time, name]) =>
          <div key={time} data-active={time === (tail ? state?.nextTailAt?.slice(11, 16) : '15:10')}><b>{time}</b><span>{name}</span></div>)}
      </div>
      <div className="on-market"><b>{!state ? '同步中' : state.tradingDay ? '交易日' : '非交易日'}</b>
        <small>{state?.serverTime.slice(0, 10)} · 上海时间</small></div>
    </div>
    {state && !state.calendarAvailable && <p className="overnight-auto-notice">已核验的交易日历未覆盖下一窗口，自动研究暂不推断日期。</p>}
    {mode === 'AFTER_CLOSE_HOLDING' && state && !state.ledgerFresh && <p className="overnight-auto-notice">账本尚未同步或已过期。收到新快照后自动研判。</p>}
    {mode === 'AFTER_CLOSE_HOLDING' && state?.holdingStatus === 'EMPTY' && <p className="overnight-auto-notice">账本当前没有未平仓股票。记入真实买入后，盘后会自动纳入研判。</p>}
    {mode === 'AFTER_CLOSE_HOLDING' && state?.tradingDay && state.holdingStatus === 'WINDOW_CLOSED' && <p className="overnight-auto-notice">今日盘后窗口已结束。未完成的持仓将在下一交易日继续处理。</p>}
    <div className="on-window"><div className="overnight-auto-section-title"><h5>{mode === 'TAIL_ENTRY' ? '隔夜观察候选' : '持仓研判'} <em>{results.length}</em></h5><span>{latestDay ? `最近窗口 ${latestDay} ${dataThrough ? '· 行情截止 ' + formatTime(dataThrough) : ''}` : '等待首个交易窗口'}</span></div>
    {windows.length > 1 && <div className="overnight-window-filter" role="group" aria-label="判断窗口"><span>判断窗口</span>{windows.map(cutoff => <button type="button" key={cutoff} aria-pressed={cutoff === activeWindow} onClick={() => { setChosenWindow(cutoff); setSelected(undefined); }}>{cutoff}</button>)}</div>}
    </div>
    {tail && latestDay === state?.serverTime.slice(0, 10) && latest.filter(job => job.phase === 'DISCOVER' && job.poolRisk
      && job.poolRisk.day === latestDay && (!activeWindow || job.cutoff === activeWindow || !windows.includes(job.cutoff)))
      .map(job => job.poolRisk && <LivePoolRisk key={job.key} day={job.poolRisk} cutoff={job.cutoff} />)}
    {!results.length && <div className="overnight-quiet-state" data-issue={!!problem}>
      <h4>{!state ? error ? '暂时无法读取研究状态' : '正在读取研究状态' : problem ? states[problem.status] : pool?.candidates?.length ? '候选已准备，等待决策窗口' : latest.some(job => job.status === 'EMPTY') ? '本轮暂无合格候选' : '等待自动研究结果'}</h4>
      <p>{problem ? `${problem.cutoff} · ${problem.reason ?? '请查看运行状态'}` : mode === 'TAIL_ENTRY' ? '14:20 / 14:40 扫描候选，14:30 / 14:45 冻结判断。保持服务运行即可，无需手动选股。' : '交易日 15:10 起自动研判真实持仓，成本与数量来自账本。'}</p>
      {!!pool?.candidates?.length && <small>{pool.candidates.map(item => item.instrumentName || item.instrumentCode).join(' · ')}</small>}
    </div>}
    {research.some(job => job.key.includes('|RECOVERY|')) && <p className="overnight-auto-notice">含人工事后补跑：候选采集晚于原决策窗口，仅供复盘，不是当时已生成的预测。</p>}
    {windowJob?.quoteCheck && <p className="overnight-auto-detail-note">决策前复核 · 含扩展池 {Object.keys(windowJob.quoteCheck.verified).length} 只取得复核报价 · {Object.keys(windowJob.quoteCheck.excluded).length} 只未通过或报价过期
      {Object.entries(windowJob.quoteCheck.excluded).map(([code, reason]) => <span key={code}>　{code} {reason}</span>)}</p>}
    {windowJob?.shadowError && <p className="overnight-auto-notice">V2 本次计算失败，原预测已独立保留。</p>}
    {research.some(job => job.cutoff === activeWindow && job.shadowStudy?.environmentError) &&
      <p className="overnight-auto-notice">市场与行业实验未完成，其他预测仍可查看。</p>}
    {shadowJob?.shadowStudy?.scanPathError && <p className="overnight-auto-notice">尾盘变化实验未完成，保留其他研判结果。</p>}
    {research.some(job => job.cutoff === activeWindow && job.shadowStudy?.continuationError) &&
      <p className="overnight-auto-notice">量价实验未完成，仍保留原预测与其他实验结果。</p>}
    {research.some(job => job.cutoff === activeWindow && job.shadowStudy?.stagedError) &&
      <p className="overnight-auto-notice">分段与融合实验本次计算失败，原预测和 V2 结果仍可查看。</p>}
    {(windowJob?.selectionError || windowJob?.shadowStudy?.selectionError) &&
      <p className="overnight-auto-notice">联合排序暂时无法核验，仍可查看原分时估计。</p>}
    {available.length > 1 && <div className="overnight-window-filter on-view-switch" role="group" aria-label="候选排序">
      {board ? <>
        <button type="button" aria-pressed={activeRanking === 'board'} onClick={() => setRankingView('board')}>候选主榜</button>
        <select aria-label="其他候选视图" value={activeRanking} onChange={e => setRankingView(e.target.value as RankingView)}>
          <option value="board">{activeRanking === 'board' ? '其他排序与退出时点' : '返回候选主榜'}</option>
          {available.slice(1).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
      </> : available.map(([key, label]) => <button type="button" key={key} aria-pressed={activeRanking === key}
        title={key === 'direction' ? '按次日收盘上涨概率排序' : undefined} onClick={() => setRankingView(key)}>{label}</button>)}
    </div>}
    {activeRanking === 'board' && board && sourceJob ? <SelectionTable key={sourceJob.key} job={sourceJob} board={board}
      onSelect={code => setSelected(`${sourceJob.key}-${code}`)} /> : activeRanking === 'shadow' && shadowJob ? <ShadowRanking key={shadowJob.key} job={shadowJob}
      onSelect={code => setSelected(`${shadowJob.key}-${code}`)} /> : activeRanking === 'horizon' && sourceJob ? <HorizonRanking key={sourceJob.key} job={sourceJob}
      onSelect={code => setSelected(`${sourceJob.key}-${code}`)} /> : activeRanking === 'factor' && factorJob?.quantFactors ? <OvernightFactorRanking data={factorJob.quantFactors} results={factorJob.results}
      onSelect={code => setSelected(`${factorJob.key}-${code}`)} /> : <>
    {mode === 'TAIL_ENTRY' && results.length > 0 && <p className="overnight-auto-detail-note">
      {directionRanked ? `已研究 ${results.length} 只，按次日收盘上涨概率排列。历史比例和证据不足项列后。`
        : '本窗缺少可区分个股的收盘上涨概率，保留扫描顺序。'}</p>}
    <div className="overnight-candidate-list">{visibleResults.map(({ job, result, direction }) => {
      const net = job.shadowStudy?.distribution?.targets['10:00']?.rows?.find(
        r => r.reportId === result.reportId && r.code === result.instrumentCode);
      const calibration = job.shadowStudy?.direction?.rows?.find(r => r.code === result.instrumentCode);
      const env = job.shadowStudy?.environment?.rows.find(r => r.reportId === result.reportId && r.code === result.instrumentCode);
      const extra = job.shadowStudy?.continuation?.direction.rows.find(r => r.reportId === result.reportId && r.code === result.instrumentCode);
      const blend = job.shadowStudy?.staged?.direction.rows?.find(r => r.reportId === result.reportId && r.code === result.instrumentCode);
      const candidate = job.candidates?.find(item => item.instrumentCode === result.instrumentCode);
      const currentTarget = direction?.target === 'NEXT_SESSION_CLOSE_VS_DECISION_PRICE';
      const prior = isBaselineDirection(direction);
      const probability = currentTarget && !prior ? direction?.upProbability : undefined;
      const band = probability == null ? null : directionBand(probability);
      return <button type="button" className="overnight-candidate" key={`${job.key}-${result.instrumentCode}`}
        onClick={() => setSelected(`${job.key}-${result.instrumentCode}`)}>
        <span className="overnight-candidate-name"><b>{candidate?.instrumentName ?? job.instrumentName ?? result.instrumentCode}</b><small>{result.instrumentCode} · {job.cutoff}{job.key.includes('|RECOVERY|') ? ' · 事后补跑' : ''}</small></span>
        <span><small>次日收盘判断</small><strong data-change={band ?? 0}>{band == null ? '证据不足' : band > 0 ? '偏涨' : band < 0 ? '偏跌' : '不明确'}</strong><small>{prior ? '尚未发现模型优势' : direction?.validated ? '已通过前瞻验证' : probability == null ? states[result.status] ?? '等待有效预测' : '预测仍在验证'}</small></span>
        <span><small>上涨概率</small><strong>{probability == null ? '—' : `${(probability * 100).toFixed(1)}%`}</strong><small>{currentTarget ? `相对 ${job.cutoff} 参考价` : direction ? '旧版口径 · 查看详情' : '等待涨跌预测'}</small></span>
        <span className="overnight-candidate-state"><b>查看依据 ↗</b>
          {mode === 'AFTER_CLOSE_HOLDING' && net && <small>
            {job.shadowStudy?.origin === 'LATE' ? '超时回看' : '分布实验'} · 10:00 净收益 {percent(net.expected)} · 亏损 ≥ 2% 概率 {(100 * net.loss).toFixed(1)}%
          </small>}
          {mode === 'AFTER_CLOSE_HOLDING' && env && <small>
            {job.shadowStudy?.origin === 'LATE' ? '超时回看' : '市场与行业'} · {(env.calibrated * 100).toFixed(1)}% · {env.industry ? `${env.industry.peers} 只同行` : '仅市场'}
          </small>}
          {mode === 'AFTER_CLOSE_HOLDING' && extra && <small>
            {job.shadowStudy?.origin === 'LATE' ? '超时回看' : '量价实验'} · {extra.fallback ? '未核验，沿用原值' : `${(extra.calibrated * 100).toFixed(1)}%`}
            {extra.supplement && ' · 补充关注'}
          </small>}
          {mode === 'AFTER_CLOSE_HOLDING' && blend && <small>
            {job.shadowStudy?.origin === 'LATE' ? '超时回看' : '方向融合'} · {blend.fallback ? '不足两项，沿用原值' : `${(blend.calibrated * 100).toFixed(1)}% · ${blend.sources.length} 项`}
          </small>}
          {mode === 'AFTER_CLOSE_HOLDING' && calibration && <small>V2 校准研究 {(calibration.calibrated * 100).toFixed(1)}% · {job.shadowStudy?.direction?.days} 个训练日</small>}
          {mode === 'AFTER_CLOSE_HOLDING' && result.projections && <small>10:00 扣费估计 {estimatedReturn(result.projections['10:00'])}</small>}
          {mode === 'AFTER_CLOSE_HOLDING' && result.dailyInputs && <small>{result.dailyInputs.day ? `${result.dailyInputs.origin === 'REPLAY' ? '因子回放' : '日线因子'} ${result.dailyInputs.day}` : '个股日线不足'}</small>}</span>
      </button>;
    })}</div>
    {mode === 'TAIL_ENTRY' && results.length > displayLimit && <div className="overnight-window-filter">
      <button type="button" aria-expanded={expanded} onClick={() => setExpanded(value => !value)}>
        {expanded ? '收起更多候选' : `查看其余 ${results.length - displayLimit} 只`}
      </button></div>}
      </>}
    <OvernightMatrix key={mode} mode={mode} records={records} names={names} onOpen={setArchive} />
    </>}
    {archive && <OvernightSheet title={`${archive.instrumentCode} · ${archive.signalDate} · ${archive.cutoff}`} onClose={() => setArchive(undefined)}>
      {renderReport(archive)}
    </OvernightSheet>}
    {selectedResult && <OvernightSheet title={`${selectedResult.job.candidates?.find(item => item.instrumentCode === selectedResult.result.instrumentCode)?.instrumentName ?? selectedResult.job.sourceStudy?.extra.find(item => item.instrumentCode === selectedResult.result.instrumentCode)?.instrumentName ?? selectedResult.job.instrumentName ?? selectedResult.result.instrumentCode} · ${selectedResult.job.cutoff}`} onClose={() => setSelected(undefined)}>
      <p>数据窗口 {selectedResult.job.signalDate} {selectedResult.job.cutoff} · 入选观察不等于看涨。</p>
      {selectedResult.job.selectionBoard && <SelectionReading board={selectedResult.job.selectionBoard}
        code={selectedResult.result.instrumentCode} reportId={selectedResult.result.reportId} />}
      {mode === 'AFTER_CLOSE_HOLDING' && <HoldingDistribution job={selectedResult.job}
        code={selectedResult.result.instrumentCode} reportId={selectedResult.result.reportId} />}
      {selectedResult.job.quantFactors && mode === 'AFTER_CLOSE_HOLDING' && <HoldingFactorContext context={selectedResult.job.quantFactors}
        stock={selectedResult.job.quantFactors.stocks?.[selectedResult.result.instrumentCode]} />}
      {selectedResult.result.dailyInputs?.origin === 'REPLAY' && <DailyReading data={selectedResult.result.dailyInputs} />}
      {selectedResult.result.reason && <p>{selectedResult.result.reason}</p>}
      {(() => {
        const report = records.find(item => item.id === selectedResult.result.reportId);
        return report ? renderReport(report) : <><HorizonReadings estimates={selectedResult.result.projections}
          daily={selectedResult.result.dailyInputs?.origin === 'REPLAY' ? undefined : selectedResult.result.dailyInputs} />
          <p>{selectedResult.result.warnings?.join('；') || '此处显示窗口留存的摘要，完整档案超出最近记录范围。'}</p></>;
      })()}
    </OvernightSheet>}
    {tool && <OvernightSheet title={tool === 'runtime' ? '运行状态' : '模型研究'} onClose={() => setTool(undefined)}>
      {detailsNotice && <p role="status">{detailsNotice}</p>}
      {tool === 'research' ? <>{details.state && <OvernightJointPanel state={details.state.joint} mode={mode} />}
        {details.state && !details.state.joint && <p>模型信息尚未就绪，连接恢复后自动更新。</p>}
        {mode === 'TAIL_ENTRY' && research.map(job => <OvernightJointRanking key={job.key} job={job} />)}
        <OvernightHistoryStatus history={details.state?.history} /></> : <>
        <p>{headline} · 最近心跳 {formatTime(state?.heartbeat?.lastTickAt)}</p>
        {details.state?.history?.archive && <p>档案覆盖 {details.state.history.archive.firstGeneratedAt?.slice(0, 10) ?? '—'} 至 {details.state.history.archive.lastGeneratedAt?.slice(0, 10) ?? '—'} · {details.state.history.archive.signalDays} 个信号日 / {details.state.history.archive.recordCount} 份记录，其中 {details.state.history.archive.directionCount} 份含涨跌概率。记录数量不代表预测成功数量。</p>}
        <p>心跳代表任务服务状态，不代表行情新鲜度。页面每 30 秒自动更新。</p>
        {state?.heartbeat?.error && <p role="alert">{state.heartbeat.error}</p>}
        <div className="overnight-run-list">{latest.map(job => <article key={job.key}><header><b>{job.cutoff} · {job.phase === 'DISCOVER' ? '市场扫描' : job.instrumentName ?? '自动研判'}</b><span>{states[job.status] ?? job.status}</span></header>
          {job.windowDiagnostic && <p>扫描{job.windowDiagnostic.scanStatus === 'NOT_STARTED' ? '未启动' : '未按时完成'} · 上次心跳 {formatTime(job.windowDiagnostic.previousTickAt)} · 发现缺口 {formatTime(job.windowDiagnostic.detectedAt)}。未用事后数据补写预测。</p>}
          <p>{job.reason ?? '暂无补充信息'}</p>{job.scope && <small>{job.scope} · 读取 {job.observedCount} 只 / 时间有效 {job.freshCount} 只</small>}</article>)}</div>
        {!latest.length && <p>当前场景暂无运行记录。</p>}
      </>}
    </OvernightSheet>}
  </section>;
}
