import { useEffect, useRef, useState, type ReactNode } from 'react';
import { AccountTrend } from './AccountTrend';
import { paperTierLabels, paperTierNote } from './paperTier';
import type { CrossCampaign } from './CrossSectionResearch';
import { TradeReview, type TrialSource } from './TradeReview';
import { StageAttribution } from './StageAttribution';
import { RegimeReview } from './RegimeReview';
import { StrategyDecay } from './StrategyDecay';
import { StrategyMix } from './StrategyMix';
import { MixCohort } from './MixCohort';
import { ForwardReviewDetail, ReviewPreview, reviewLabels, reviewRate } from './ForwardReview';
import { VariantComparison } from './VariantComparison';
import { TerminalSeries } from './TerminalSeries';
import './DailyResearchDesk.css';

type Study = CrossCampaign['studies'][number];
type Phase = 'development' | 'holdout';
type Sample = NonNullable<NonNullable<Study['execution']>[Phase]>;
type Entry = { key: string; batch: CrossCampaign; study?: Study };
export type ResearchObservation = { job: number; source: string; start?: string; end: string; detail: string };
type ObjectiveResult = { fillDays?: number } & (
  { reason: string } | { met: boolean; gap: number; netGap: number }
);
export type DiscoveryPlan = {
  source: { id: string; title: string; start: string; end: string; job?: number | null; mechanism: string; kind?: string;
    detail: string; idea: string; contrast: string; counterexample: string; fingerprint: string };
  hypothesis: string; comparison: string; falsifier: string; alternatives: string[]; criterion: string;
  capital: number; chosenAt: string; frozenAt: string | null; fingerprint: string;
  executionIssue?: string | null;
  window?: { start: string; developmentEnd: string; holdoutStart: string; end: string; holdoutDays: number } | null;
};
export type DiscoveryTest = Record<Phase, ObjectiveResult> & {
  metric: 'NET'; frozenAt: string; fingerprint: string; source: DiscoveryPlan['source'];
};
export type RevisionTest = Record<Phase, ObjectiveResult> & {
  parent: number; comparator: 'PARENT' | 'INTERNAL'; basis: ResearchObservation;
  metric: 'NET' | 'FEES' | 'DRAWDOWN'; frozenAt: string; change: string; counterexample: string;
};
type PhaseEffect = {
  reason: string; decisionDays: number; excludedDays: number; unknownDays: number;
  checked: number; missing: number; hits: number; hitDays: number; hitSameTargetDays: number;
  targetDays: number; targetSameFillDays: number; orderDays: number; fillDays: number;
  firstCheck?: { day: string; code: string };
  examples: { day: string; codes: string[]; targetChanged: boolean; opening: string; fillChanged: boolean }[];
};
export type RevisionEffect = Record<Phase, PhaseEffect> & {
  comparator: 'PARENT' | 'INTERNAL'; unavailableInputs: string[];
  probeLine?: number; terminalChanges?: string[];
  rightsChanges?: { phase: Phase; side: 'strategy' | 'control'; archived: number; replay: number }[];
};
const phases = { development: '开发段', holdout: '留出段' } as const;
type Panel = 'mix' | 'cohort' | 'decay';
export const studyLink = /^#cross-research-(\d+)(-forward)?(-mix|-cohort|-decay)?$/;
const filters = ['全部', '历史回测', '前向研究'] as const;
const rate = new Intl.NumberFormat('zh-CN', {
  style: 'percent', minimumFractionDigits: 2, maximumFractionDigits: 2, signDisplay: 'exceptZero',
});

function result(value: number | null | undefined, points = false) {
  if (value == null) {
    return '—';
  }
  const text = rate.format(value);
  return <span className={value > 0 ? 'positive' : value < 0 ? 'negative' : undefined}>
    {points ? text.slice(0, -1) : text}
  </span>;
}

function status({ batch, study }: Entry) {
  if (study?.error || batch.state === 'FAILED') {
    return '执行失败';
  }
  if (study?.versions.length) {
    return '前向研究';
  }
  if (study?.replicatesControl) {
    return '对照复验';
  }
  if (study?.holdout) {
    return '历史回测';
  }
  return batch.state === 'WAITING_DATA' ? '等待数据' : '探索中';
}

function sampleOf(study: Study | undefined, phase: Phase) {
  return (study?.dailyExecution ?? study?.execution)?.[phase];
}

function entryKey(batch: CrossCampaign, study?: Study) {
  return batch.id + '/' + (study?.family ?? '');
}

function StudyTrend({ sample }: { sample?: Sample }) {
  const points = sample?.returnSeries;
  if (!points || points.length < 2 || points.some(point => point[1] == null)) {
    return <span title="缺少可对比的整手净值">—</span>;
  }
  return <AccountTrend values={points.map(([at, value]) => ({ at, equity: 1 + value! }))} />;
}

function StudyChart({ sample }: { sample: Sample }) {
  const [cursor, setCursor] = useState<number>();
  const series = sample.returnSeries;
  if (!series?.length || sample.strategy.net == null) {
    return <p className="dr-unavailable">{sample.strategy.net == null ? '缺少可用的整手估值' : '未归档逐日净值'}</p>;
  }
  return <div className="dr-curve" onMouseLeave={() => setCursor(undefined)}>
    <TerminalSeries title="累计收益" labels={series.map(row => row[0])}
      selected={cursor ?? series.length - 1} onPick={setCursor} baseline={0} height={186}
      format={value => rate.format(value)}
      lines={[
        { name: '策略', color: 'var(--st-cyan)', values: series.map(row => row[1]), area: true },
        { name: '对照', color: 'var(--st-indigo)', values: series.map(row => row[2]) },
        { name: '沪深 300', color: 'var(--st-ink-soft)', values: series.map(row => row[3]), dashed: true },
      ]} />
  </div>;
}

function WindowNote({ batch, study }: Pick<Entry, 'batch' | 'study'>) {
  const locked = batch.dailyWindow;
  const holdout = sampleOf(study, 'holdout');
  const days = holdout?.days ?? study?.holdout?.days ?? locked?.holdoutDays;
  const short = days != null && days <= 20;
  const idle = holdout?.strategy.fills === 0;
  if (!locked && !short && !idle) {
    return null;
  }
  return <div className="dr-window" aria-label="日频样本核对">
    {locked && <span title={`开发至 ${locked.developmentEnd}，留出自 ${locked.holdoutStart}`}>
      已冻结 {locked.sessions} 日 · 开发 {locked.sessions - locked.holdoutDays} 日 · 留出 {locked.holdoutDays} 日
    </span>}
    {short && <span>留出仅 {days} 日，短期结果需跨年复核</span>}
    {idle && <span>留出零成交，无法判断选股收益</span>}
    <a href="?agentView=strategy&quantTab=longHorizon">跨年检验与旧研究复盘 ↗</a>
  </div>;
}

function StudyPreview({ entry, phase, forward, expanded, toggle, compare, diagnose }: {
  entry: Entry; phase: Phase; forward: boolean; expanded: boolean; toggle: () => void; compare?: () => void;
  diagnose?: () => void;
}) {
  const { batch, study } = entry;
  const sample = sampleOf(study, phase);
  const range = sample?.start ? sample : study?.[phase];
  const net = sample?.strategy.net;
  const control = sample?.control.net;
  const dd = sample?.strategy.maximumDrawdown;
  return <section className="dr-preview" aria-label="选中研究概览">
    <div className="dr-title">
      <h4><span>#{batch.id}</span> {study?.name ?? '研究进度'}</h4>
      {!expanded && diagnose && <button type="button" onClick={diagnose}>失效诊断</button>}
      {!expanded && compare && <button type="button" onClick={compare}>策略互补</button>}
      <button type="button" aria-expanded={expanded} onClick={toggle}>{expanded ? '收起详情 ↑' : '查看详情 ↓'}</button>
    </div>
    {forward && study?.forwardReview ? <ReviewPreview review={study.forwardReview} versions={study.versions} /> : <>
      <div className="dr-context">
        {phases[phase]}{range && ` · ${range.start} 至 ${range.end}`}{range?.days != null && ` · ${range.days} 日`}
        {sample && ` · ${study?.dailyExecution ? '日线近似' : '五分钟撮合'} · 整手 ${sample.capital.toLocaleString('zh-CN')} 元`}
        <WindowNote batch={batch} study={study} />
      </div>
      {sample ? <>
        <div className="dr-metrics">
          <div>扣费收益<b>{result(net)}</b></div>
          <div>较对照 / 百分点<b>{result(net != null && control != null ? net - control : null, true)}</b></div>
          <div>最大回撤<b>{dd == null ? '—' : rate.format(-Math.abs(dd))}</b></div>
          <div>成交 / 笔<b>{sample.strategy.fills}</b></div>
        </div>
        <StudyChart sample={sample} key={entry.key + phase} />
      </> : <p className="dr-unavailable">{study?.error || study?.notice ||
        (study ? phases[phase] + '暂无整手回放，已有的研究结果可在详情中查看。' : batch.message)}</p>}
    </>}
    {batch.discoveryPlan?.executionIssue ? <div className="dr-hypothesis">
      <b>执行偏差</b><p title={batch.discoveryPlan.executionIssue}>{batch.discoveryPlan.executionIssue}</p>
    </div> : (study?.hypothesis || batch.discoveryPlan) && <div className="dr-hypothesis">
      <b>{batch.discoveryPlan ? '独立选题' : '研究假设'}</b>
      <p title={study?.hypothesis || batch.discoveryPlan?.source.idea}>
        {study?.hypothesis || batch.discoveryPlan?.source.idea}
      </p>
    </div>}
  </section>;
}

const objectives = { NET: '提高扣费净额', FEES: '减少税费', DRAWDOWN: '降低最大回撤' };

function gap(value: number, points = false) {
  const number = value.toLocaleString('zh-CN', {
    minimumFractionDigits: 2, maximumFractionDigits: points ? 6 : 2, signDisplay: 'exceptZero',
  });
  return <span className={value > 0 ? 'positive' : value < 0 ? 'negative' : undefined}>
    {number}{points ? ' 个百分点' : ' 元'}
  </span>;
}

function DiscoveryReview({ plan, study, phase, change, message }: {
  plan: DiscoveryPlan; study?: Study; phase: Phase; change: (phase: Phase) => void; message: string;
}) {
  const { source, frozenAt, fingerprint } = plan;
  const test = study?.discoveryTest;
  const locked = test && fingerprint && test.fingerprint === fingerprint && test.frozenAt === frozenAt &&
    test.source.fingerprint === source.fingerprint && test.metric === 'NET';
  const period = sampleOf(study, phase);
  const clock = (frozenAt ?? plan.chosenAt).slice(0, 16).replace('T', ' ');
  return <section className="dr-effect dr-feedback dr-discovery" aria-label="独立选题与扣费检验">
    <header><h4>独立选题 · {source.mechanism} · {source.title}</h4>
      <small>{frozenAt ? '冻结' : '选题'}于 {clock} 北京时间{fingerprint && ' · ' + fingerprint}</small></header>
    {plan.executionIssue && <p className="dr-discovery-warning">
      <b>执行偏差</b>{plan.executionIssue}。保留原始回放，仅供排查。
    </p>}
    <div className="dr-discovery-body">
      <div>
        {source.kind === '研究文献' ? <p><b>文献依据</b>{source.detail}</p> :
          <p><b>历史观察{source.job && ' #' + source.job}</b>{source.start} 至 {source.end}　{source.detail}</p>}
        <p><b>待检验假设</b>{study?.hypothesis || source.idea}</p>
        <p><b>对照设计</b>{study?.controlDescription || source.contrast}</p>
        <p><b>可能的反例</b>{source.counterexample}</p>
      </div>
      <div>
        <p><b>扣费净额差</b>主策略减对照 · 各 {plan.capital.toLocaleString('zh-CN')} 元</p>
        {locked ? <>
          <div className="dr-phase" role="group" aria-label="独立选题检验区间">
            {(['development', 'holdout'] as const).map(key => {
              const score = plan.executionIssue && !('reason' in test[key])
                ? { reason: '执行与假设不一致' } : test[key];
              return <button type="button" key={key} aria-pressed={phase === key} onClick={() => change(key)}>
                {phases[key]} · {'reason' in score ? '无法评价' : score.met ? '高于对照' : '未超过对照'}
                {'reason' in score ? <small>{score.reason}</small> : <>
                  <strong>{gap(score.netGap)}</strong>
                  <small>成交不同 {score.fillDays} 日</small>
                </>}
              </button>;
            })}
          </div>
          {period && <p>{phases[phase]} · {study?.dailyExecution ? '日线开盘近似' : '开盘五分钟撮合'}
            {period.start && ' · ' + period.start + ' 至 ' + period.end}</p>}
        </> : <p>{test ? '冻结记录与检验结果不一致，暂不比较。' : study?.error || message || '等待回放结果'}</p>}
        {!period && plan.window && <p>开发段 {plan.window.start} 至 {plan.window.developmentEnd}
          <br />留出段 {plan.window.holdoutStart} 至 {plan.window.end} · {plan.window.holdoutDays} 日</p>}
        <p>{plan.criterion}</p>
      </div>
    </div>
    <details>
      <summary>证伪条件与选题范围 · 历史区间可能与其他实验重叠</summary>
      <p><b>选题原文</b>以下为最初提议。区间、交易规则和费用以冻结程序及系统实际回放为准。</p>
      <p>{plan.hypothesis}</p>
      <p>{plan.comparison}</p>
      <p><b>证伪条件</b>{plan.falsifier}</p>
      <p><b>其他备选线索</b>{plan.alternatives.join('、') || '本次仅有一个候选方向'}</p>
    </details>
  </section>;
}

function ResearchFeedback({ study, phase }: { study: Study; phase: Phase }) {
  const test = study.revisionTest;
  if (!test) {
    const rows = study.researchObservations;
    if (phase !== 'development' || !rows?.length) {
      return null;
    }
    return <section className="dr-effect dr-feedback" aria-label="开发段研究反馈">
      <header><h4>下一轮研究参考</h4><small>按开发段档案复核 · {rows[0].start} 至 {rows[0].end}</small></header>
      {rows.map(row => <p key={row.detail}>{row.detail}</p>)}
      {rows.length > 1 && <small>对照独有的证券仅供分析选股差异，不能把对应盈亏加到主策略。</small>}
    </section>;
  }
  const { basis, metric } = test;
  const score = test[phase];
  const range = study[phase];
  const compared = test.comparator === 'PARENT' ? `原主策略 #${test.parent}` : '策略内部对照';
  const result = 'reason' in score ? '无法评价' : score.met ? '主指标改善' : '主指标未改善';
  return <section className="dr-effect dr-feedback" aria-label="预设指标核对">
    <header><h4>{phases[phase]} · {objectives[metric]} · {result}</h4>
      <small>冻结于 {test.frozenAt.slice(0, 16).replace('T', ' ')} · 北京时间</small></header>
    <p>{study.dailyExecution ? '日线开盘近似' : '开盘五分钟撮合'}
      {range && ` · ${range.start} 至 ${range.end}`} · 主策略减{compared}
      {score.fillDays != null && ` · 成交差异 ${score.fillDays} 日`}</p>
    {'reason' in score ? <p>{score.reason}</p> : <p>
      <b>{metric === 'FEES' ? '税费差' : metric === 'NET' ? '扣费净额差' : '最大回撤差'}</b>
      {gap(score.gap, metric === 'DRAWDOWN')}
      {metric !== 'NET' && <>　<b>扣费净额差</b>{gap(score.netGap)}</>}
      {score.met && score.netGap < 0 && '　主指标改善，但扣费净额下降。'}
    </p>}
    <p><b>改动</b>{test.change}</p>
    <p><b>依据</b>#{basis.job} · {basis.source} · {basis.start ? basis.start + ' 至 ' : '截至 '}{basis.end}　{basis.detail}</p>
    <p><b>可能失效的情形</b>{test.counterexample}</p>
    {range && study.revisionOf && range.start <= study.revisionOf.through &&
      <small>与原研究区间有重叠，结果仅供复验。</small>}
  </section>;
}

function RevisionDiagnosis({ data, phase, change, range }: {
  data: RevisionEffect; phase: Phase; change: (phase: Phase) => void; range?: Study[Phase];
}) {
  const row = data[phase];
  const fields = data.unavailableInputs;
  const unknown = row.decisionDays === 0 || row.unknownDays === row.decisionDays;
  const noInput = !unknown && !fields.length && !row.checked && row.missing > 0;
  const terminal = range && data.terminalChanges?.includes(range.end);
  const rights = data.rightsChanges?.filter(item => item.phase === phase);
  const first = row.firstCheck;
  const fieldNames: Record<string, string> = { rawHighs: '未复权最高价', upperLimits: '涨停价' };
  const hitLabel = fields.length ? '输入缺失' : unknown ? '无记录' :
    row.checked ? `${row.hits} 次` : row.missing ? '数据不足' : '未进入判断';
  return <section className="dr-effect" aria-label="迭代诊断">
    <header>
      <h4>迭代诊断 · {noInput ? '缺少有效输入，无法判断是否触发' : row.reason}</h4>
      <div className="dr-phase" role="group" aria-label="诊断阶段">
        {(['development', 'holdout'] as const).map(key => <button type="button" key={key}
          aria-pressed={phase === key} onClick={() => change(key)}>{phases[key]}</button>)}
      </div>
    </header>
    <p>{phases[phase]}{range && ` · ${range.start} 至 ${range.end}`} · 日线开盘近似 ·
      {data.comparator === 'PARENT' ? ' 原主策略独立对照' : ' 策略内部对照'}
      {data.probeLine && ` · 归档复验，第 ${data.probeLine} 行条件`}</p>
    <div className="dr-metrics">
      <div>可核对次日开盘<b>{row.decisionDays} 日</b></div>
      <div>有效判断<b>{unknown ? '无记录' : fields.length ? '输入缺失' : `${row.checked} 次`}</b></div>
      <div>条件触发<b>{hitLabel}</b></div>
      <div>目标差异<b>{row.targetDays} 日</b></div>
      <div>委托差异<b>{row.orderDays} 日</b></div>
      <div>成交差异<b>{row.fillDays} 日</b></div>
    </div>
    {fields.length > 0 && <p>缺少{fields.map(key => fieldNames[key] ? `${fieldNames[key]}（${key}）` : key).join('、')}，
      无法用这段历史验证新增条件。</p>}
    {first && <p>{row.missing ? '首次检查（含缺数）' : '首次判断'} {first.day} · {first.code === '*' ? '组合' : first.code}
      {row.hitDays > 0 && ` · 触发 ${row.hitDays} 日，其中 ${row.hitSameTargetDays} 日目标相同`}</p>}
    {row.targetDays > 0 && <p>目标不同的信号中，{row.targetSameFillDays} 日对应的次日成交相同。</p>}
    {(row.excludedDays > 0 || row.unknownDays > 0 || row.missing > 0) && <p>
      {[row.excludedDays && `${row.excludedDays} 日信号缺少相邻交易日，已排除`, row.unknownDays && `缺少触发记录 ${row.unknownDays} 日`,
        row.missing && `条件数据不足 ${row.missing} 次`].filter(Boolean).join(' · ')}</p>}
    {terminal && <p>{range.end} 收盘候选或目标与归档有差异，已排除当日收盘信号，保留当天成交和净值核对。</p>}
    {!!rights?.length && <p>待核权益计数（归档 → 复算） · {rights.map(item =>
      `${item.side === 'strategy' ? '策略' : '对照'} ${item.archived} → ${item.replay}`).join(' · ')}</p>}
    {!!row.examples.length && <details>
      <summary>查看信号与次日成交（前 {row.examples.length} 条）</summary>
      {row.examples.map(item => <p key={item.day}>{item.day} · {item.codes.length ?
        '触发 ' + item.codes.map(code => code === '*' ? '组合' : code).join('、') : '无已记录触发'}
        {' · 目标'}{item.targetChanged ? '不同' : '相同'} · {item.opening} 成交{item.fillChanged ? '不同' : '相同'}</p>)}
      <p>比较两组独立账本，含既有持仓和补单影响。单日差异不能直接归因于新增条件。</p>
    </details>}
  </section>;
}

export function DailyResearchDesk({ campaigns, children }: {
  campaigns: CrossCampaign[]; children: (batch: CrossCampaign, study?: Study) => ReactNode;
}) {
  const [phase, setPhase] = useState<Phase>('holdout');
  const [filter, setFilter] = useState<typeof filters[number]>('全部');
  const [query, setQuery] = useState('');
  const [selection, select] = useState<string>();
  const [trial, setTrial] = useState<{ key: string; source: TrialSource }>();
  const [forward, setForward] = useState(false);
  const [expanded, expand] = useState(false);
  const [panel, setPanel] = useState<{ key: string; view: Panel }>();
  const desk = useRef<HTMLElement>(null);
  const detail = useRef<HTMLElement>(null);
  const selectedRow = useRef<HTMLButtonElement>(null);
  const entries: Entry[] = campaigns.flatMap(batch => (batch.studies.length ? batch.studies : [undefined])
    .map(study => ({ batch, study, key: entryKey(batch, study) })));
  const matches = (entry: Entry, group: string) => group === '全部' || status(entry) === group ||
    (group === '历史回测' && entry.study?.replicatesControl);
  const keyword = query.trim().toLowerCase();
  const hasReview = entries.some(entry => !!entry.study?.forwardReview);
  const rows = entries.filter(entry => matches(entry, filter) && (!forward || !!entry.study?.forwardReview) &&
    ['#' + entry.batch.id, entry.batch.day, entry.study?.name, entry.batch.discoveryPlan?.source.title,
      entry.batch.discoveryPlan && '独立选题'].join(' ').toLowerCase().includes(keyword));
  const active = rows.find(row => row.key === selection) ?? rows[0];
  const canCompare = active?.study?.portfolioAware && active.study.selection?.mode === 'MARKET_DAILY' &&
    (!active.batch.state || active.batch.state === 'DONE');
  const canDiagnose = canCompare && !active.study?.error && (active.study?.dailyExecution || active.study?.execution);
  const view = canCompare && panel?.key === active.key && (panel.view !== 'decay' || canDiagnose) ? panel.view : undefined;
  const heading = view === 'decay' ? '失效诊断' : view === 'cohort' ? '同批观察'
    : view === 'mix' ? (forward ? '前向模拟' : phases[phase] + '回测') : undefined;
  const openPanel = (target: Panel) => {
    setPanel({ key: active.key, view: target });
    setTrial(undefined);
    expand(true);
  };
  const sample = sampleOf(active?.study, phase);
  const live = active?.study?.forwardContributions;
  const paired = live && !('reason' in live) ? live.pnlAttribution : live;
  const original = active?.study?.dailyExecution ? 'daily' : 'minute';
  const source = forward ? 'forward' : trial && trial.key === active?.key ? trial.source : original;
  const changeSource = (value: TrialSource) => {
    const pairedView = value === 'forward' && !!active.study?.forwardReview;
    setForward(pairedView);
    if (pairedView) {
      select(active.key);
      setFilter('前向研究');
    }
    setTrial({ key: active.key, source: value });
  };
  const chooseFilter = (group: typeof filter) => {
    setFilter(group);
    setForward(group === '前向研究' && hasReview);
    setTrial(undefined);
    expand(false);
  };
  const showHistory = (value: Phase) => {
    setPhase(value);
    setForward(false);
    setTrial(undefined);
  };
  const knownStocks = [sample?.contributions, live].flatMap(data =>
    data && !('reason' in data) ? data.stocks : []);

  useEffect(() => {
    function openLinkedStudy() {
      const match = studyLink.exec(window.location.hash);
      const batch = match && campaigns.find(item => item.id === Number(match[1]));
      if (!batch) {
        return;
      }
      setQuery('');
      const pairedView = !!match?.[2] && !!batch.studies[0]?.forwardReview;
      setFilter(pairedView ? '前向研究' : '全部');
      setForward(pairedView);
      setTrial(undefined);
      const linked = match?.[3];
      setPanel(linked ? { key: entryKey(batch, batch.studies[0]),
        view: linked === '-cohort' ? 'cohort' : linked === '-decay' ? 'decay' : 'mix' } : undefined);
      select(entryKey(batch, batch.studies[0]));
      expand(true);
    }
    // Following the same anchor after closing its report doesn't fire hashchange.
    const lab = desk.current?.closest<HTMLElement>('.alpha-lab');
    function reopen(event: MouseEvent) {
      const href = event.target instanceof Element && event.target.closest('a')?.getAttribute('href');
      if (href && href === window.location.hash && !event.defaultPrevented &&
        !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) {
        openLinkedStudy();
      }
    }
    openLinkedStudy();
    lab?.addEventListener('click', reopen);
    window.addEventListener('hashchange', openLinkedStudy);
    return () => {
      lab?.removeEventListener('click', reopen);
      window.removeEventListener('hashchange', openLinkedStudy);
    };
  }, [campaigns]);

  useEffect(() => {
    if (expanded) {
      detail.current?.scrollIntoView?.({ block: 'start' });
    }
  }, [expanded, active?.key, heading]);

  useEffect(() => {
    const row = selectedRow.current;
    const list = row?.parentElement;
    if (!row || !list) {
      return;
    }
    const rect = row.getBoundingClientRect();
    const bounds = list.getBoundingClientRect();
    const top = bounds.top + (list.firstElementChild?.clientHeight ?? 0);
    if (rect.top < top || rect.bottom > bounds.bottom) {
      list.scrollTop += rect.top - top - Math.max(0, (bounds.bottom - top - rect.height) / 2);
    }
  }, [active?.key, rows.length, expanded]);

  if (!entries.length) {
    return null;
  }
  const comparison = active?.study && <>
    {active.study.hasTrial && <TradeReview key={active.key} job={active.batch.id} phase={phase}
      sourceSelection={active.study.forwardReview || (expanded && sample?.pnlAttribution)
        ? { value: source, onChange: changeSource } : undefined}
      onPhase={setPhase} validation={active.study.validation} suspensions={sample?.suspensions} />}
    {!forward && active.study.variantStudy && <VariantComparison key={'variants-' + active.key} job={active.batch.id}
      study={active.study.variantStudy} phase={phase} onPhase={showHistory} />}
  </>;
  return <article ref={desk} className="rw-panel dr-desk" aria-label="沪深日频策略研究">
    <header>
      <h4>沪深日频策略研究</h4>
      <div className="dr-filter" role="group" aria-label="研究状态">
        {filters.map(group => <button key={group} type="button" aria-pressed={filter === group}
          onClick={() => chooseFilter(group)}>
          {group}<b>{entries.filter(entry => matches(entry, group)).length}</b>
        </button>)}
      </div>
      <label className="dr-search">
        <svg width="14" height="14" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
          <circle cx="8" cy="8" r="6" /><path d="m12.5 12.5 5 5" />
        </svg>
        <input type="search" value={query} onChange={event => { setQuery(event.target.value); expand(false); }}
          aria-label="搜索日频研究" placeholder="策略名称、编号或日期" />
      </label>
      <div className="dr-phase" role="group" aria-label="日频回测阶段">
        {(['development', 'holdout'] as const).map(key => <button type="button" key={key}
          aria-pressed={!forward && phase === key} onClick={() => showHistory(key)}>{phases[key]}</button>)}
        {hasReview && <button type="button" aria-pressed={forward}
          onClick={() => chooseFilter('前向研究')}>前向验证</button>}
      </div>
    </header>
    {active ? <div className="dr-workspace" data-compact={!forward && rows.length <= 5}>
      <div className="dr-list" role="group" aria-label="日频策略列表" data-forward={forward}>
        <div className="dr-head dr-row"><span>编号</span><span>{forward ? '收盘日' : '研究日'}</span><span>策略名称</span>
          <span>{forward ? '研发判断' : '状态'}</span><span>{forward ? '较对照 / 百分点' : '回测走势'}</span><span>扣费收益</span></div>
        {rows.map(row => {
          const { batch, study, key } = row;
          const sample = sampleOf(study, phase);
          const review = forward ? study?.forwardReview : undefined;
          const day = forward ? review?.total?.end : batch.day;
          const state = review ? reviewLabels[review.verdict] : batch.discoveryPlan?.executionIssue ? '执行偏差'
            : study?.paperTier ? paperTierLabels[study.paperTier] : status(row);
          return <button type="button" className="dr-row" key={key} aria-pressed={active.key === key}
            ref={active.key === key ? selectedRow : undefined}
            aria-label={`研究 #${batch.id} ${study?.name ?? '研究进度'} · ${state}`}
            onClick={() => { select(key); expand(false); }}>
            <span>#{batch.id}</span><time dateTime={day} title={day}>{day?.slice(5) ?? '待核'}</time>
            <strong title={study?.name ?? batch.message}>
              {batch.discoveryPlan && <span className="dr-new-idea">独立</span>}
              {study?.name ?? batch.discoveryPlan?.source.title ?? batch.message}
            </strong>
            {review ? <>
              <span data-verdict={review.verdict} title={review.reason}>{state}</span>
              <span className="fr-gap">{review.total ? reviewRate(review.total.gap, true) : '—'}</span>
              <b>{review.total ? reviewRate(review.total.strategy.net) : '—'}</b>
            </> : <>
              <span data-status={state} data-paper-tier={study?.paperTier}
                title={study?.paperTier ? paperTierNote(study.paperTier, study.tierReasons) : undefined}>{state}</span>
              <StudyTrend sample={sample} />
              <b>{sample?.strategy.net == null ? (sample ? '缺估值' : '无回放') : result(sample.strategy.net)}</b>
            </>}
          </button>;
        })}
      </div>
      <StudyPreview entry={active} phase={phase} forward={forward} expanded={expanded}
        compare={canCompare ? () => openPanel('mix') : undefined}
        diagnose={canDiagnose ? () => openPanel('decay') : undefined}
        toggle={() => { setPanel(undefined); expand(!expanded); }} />
    </div> : <div className="dr-empty" role="status">没有匹配的研究
      <button type="button" onClick={() => { setQuery(''); chooseFilter('全部'); }}>重置筛选</button>
    </div>}
    {!expanded && comparison}
    {active && expanded && <section className="dr-detail" ref={detail} key={active.key}
      id={'cross-research-' + active.batch.id} aria-label="日频研究详情">
      <div className="dr-title">
        <h4>#{active.batch.id} {active.study?.name ?? '研究进度'} · {heading ?? status(active)}</h4>
        {canCompare && <div className="dr-phase" role="group" aria-label="日频研究视图">
          <button type="button" aria-pressed={!view} onClick={() => setPanel(undefined)}>单策略复盘</button>
          {canDiagnose && <button type="button" aria-pressed={view === 'decay'} onClick={() => openPanel('decay')}>失效诊断</button>}
          <button type="button" aria-pressed={view === 'mix'} onClick={() => openPanel('mix')}>策略互补</button>
          <button type="button" aria-pressed={view === 'cohort'} onClick={() => openPanel('cohort')}>同批观察</button>
        </div>}
        <button type="button" onClick={() => { expand(false); desk.current?.scrollIntoView?.({ block: 'start' }); }}>返回列表 ↑</button>
      </div>
      {view === 'decay' && active.study ? <StrategyDecay job={active.batch.id} family={active.study.family}
        initial={phase} source={original} /> : view === 'cohort' ?
        <MixCohort job={active.batch.id} settled={active.study?.forwardReview?.total?.end} />
        : view === 'mix' && active.study ? <StrategyMix key={active.key} job={active.batch.id} family={active.study.family} phase={phase}
        source={forward ? 'forward' : original} onPhase={showHistory} settled={active.study.forwardReview?.total?.end}
        onForward={active.study.forwardReview ? () => changeSource('forward') : undefined} /> : <>
        {forward && active.study?.forwardReview && <ForwardReviewDetail
          review={active.study.forwardReview} versions={active.study.versions} />}
        {!forward && source === original && active.batch.discoveryPlan &&
          <DiscoveryReview plan={active.batch.discoveryPlan} study={active.study} message={active.batch.message}
            phase={phase} change={showHistory} />}
        {!forward && source === original && active.study && <ResearchFeedback study={active.study} phase={phase} />}
        {canCompare && active.study && (source === original || forward) &&
          <RegimeReview job={active.batch.id} family={active.study.family} phase={phase} source={source}
            settled={active.study.forwardReview?.total?.end} onPhase={showHistory}
            onForward={active.study.forwardReview ? () => changeSource('forward') : undefined} />}
        {!forward && active.study?.revisionEffect && <RevisionDiagnosis data={active.study.revisionEffect}
          phase={phase} change={showHistory} range={active.study[phase]} />}
        {sample?.pnlAttribution && <StageAttribution key={phase} history={sample.pnlAttribution}
          forward={paired} phase={phase} onPhase={showHistory} source={source} original={original}
          onForward={() => changeSource('forward')}
          names={Object.fromEntries(knownStocks.filter(row => row.name).map(row => [row.code, row.name!]))} />}
        {comparison}
        {children(active.batch, active.study)}
      </>}
    </section>}
  </article>;
}
