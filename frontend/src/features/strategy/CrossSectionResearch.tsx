import { useState } from 'react';
import { DatedStockSelection, type Selection } from './DatedStockSelection';
import { ManagedAttribution, type PairedAttribution } from './ManagedAttribution';
import type { Validation } from './StrategyValidation';
import type { StageReport } from './StageAttribution';
import type { ForwardReview } from './ForwardReview';
import type { VariantStudy } from './VariantComparison';
import { DailyResearchDesk, type DiscoveryPlan, type DiscoveryTest, type ResearchObservation,
  type RevisionEffect, type RevisionTest } from './DailyResearchDesk';
import { paperTierLabels, paperTierNote, type PaperTier } from './paperTier';
import { qualityFields } from './FinancialCrossSection';
type Sample = {
  start: string;
  end: string;
  days: number;
  maxStocks: number;
  net: number;
  baseline: number;
  benchmark: number;
  maximumDrawdown: number;
  dailyVolatility?: number | null;
  baselineDailyVolatility?: number | null;
  carriedMarks: number;
};

type DailyStudy = {
  stability?: { eligible: boolean; days?: number; wins: number; reasons: string[];
    blocks: { start: string; end: string; net: number; control: number; benchmark: number }[] };
  paperTier?: PaperTier | null;
  tierReasons?: string[];
  family: string;
  selection?: Selection;
  portfolioAware?: boolean;
  variantStudy?: VariantStudy;
  hasTrial?: boolean;
  validation?: Validation;
  replicatesControl?: boolean;
  revisionEffect?: RevisionEffect;
  revisionTest?: RevisionTest;
  discoveryTest?: DiscoveryTest;
  researchObservations?: ResearchObservation[];
  revisionOf?: { job: number; version?: number; through: string; comparison: string;
    trigger?: { kind: 'FORWARD' | 'HISTORY' | 'DEVELOPMENT' | 'LEADER'; label?: string; through: string } };
  forwardContributions?: PairedAttribution;
  forwardReview?: ForwardReview;
  name: string;
  hypothesis: string;
  originalMethod: string;
  adaptation: string;
  falsifier: string;
  controlDescription: string;
  source?: string;
  development?: Sample;
  holdout?: Sample;
  forward?: { id: number; day: string; days: number; net: number; excess: number | null }[];
  funding?: { amount: number; reason: string };
  execution?: { development?: ExecutionSample; holdout?: ExecutionSample };
  dailyExecution?: { method?: string; development?: ExecutionSample; holdout?: ExecutionSample; unavailableDates: Record<string, string>;
    alignedSignal?: { development?: AlignedSignal; holdout?: AlignedSignal } };
  targetExecution?: DailyStudy["dailyExecution"];
  labelClock?: string;
  nextHypothesis?: string;
  followupJob?: number;
  quoteAudit?: ExecutionSample & { officialClosesAdded: number };
  octoberAttribution?: {
    start: string; end: string; reproduced: { strategy: boolean; control: boolean };
    strategy: Contribution; control: Contribution;
  };
  versions: { id: number; capital: number; status?: string; control?: boolean; lifecycle?: string;
    exposure?: { targetHeld: number; targetCount: number; deviation: number; stale: number };
    plan?: { day: string; orders: number; targets: number; belowLot: number; missingRaw: number; belowLotWeight?: number;
      targetExecution?: boolean; consumed?: boolean } }[];
  error?: string;
  notice?: string;
  review?: string;
  supplementalReview?: string;
};

type AlignedSignal = Pick<Sample, "start" | "end" | "days" | "net" | "baseline" | "benchmark">;

type ExecutionLeg = {
  net: number | null;
  fees: number;
  fills: number;
  observedOpening: number;
  requested: number;
  staleMarks: number;
  unresolvedActionDays: number;
  meanDeviation: number | null;
  averageTargetHeld: number | null;
  meanExposure?: number | null;
  maximumDrawdown?: number | null;
  completion?: { fullOrders: number; partialOrders: number; unfilledOrders: number; retryOrders: number };
};

type ExecutionSample = {
  pnlAttribution?: StageReport;
  suspensions?: Record<string, Record<string, number>>;
  start?: string;
  end?: string;
  days?: number;
  returnSeries?: [day: string, strategy: number | null, control: number | null, benchmark: number | null][];
  contributions?: PairedAttribution;
  capital: number;
  benchmark?: number;
  strategy: ExecutionLeg;
  control: ExecutionLeg;
  dailyVolatility?: number | null;
  baselineDailyVolatility?: number | null;
};

type Contribution = {
  net: number | null;
  carriedMarks: number;
  industries: { key: string; contribution: number }[];
};

type SignalSummary = {
  rankIc: number | null;
  ic: number | null;
  spread: number | null;
  icDays: number;
  stocks: number;
  signals: number;
  buckets: (number | null)[];
};

type DiscoveryEvidence = {
  development: SignalPhase;
  holdout?: SignalPhase;
  a06?: {
    start: string;
    end: string;
    outcomes: { phase: string; market: string; n: number; days: number; mean: number | null;
      intraday: number | null; overnight: number | null }[];
    matchedEntries?: { phase: string; market: string; horizon: number; mode: string; n: number; days: number;
      net: number | null; opening: number | null }[];
    regime?: {
      asOf: string;
      historical: { phase: string; start: string; end: string; eligibleDays: number; days: number;
        arms: { label: string; net: number; fills: number; timing: { buckets: Record<string, number> } }[] }[];
      fresh: { day: string; n: number; priced10: number; matured: number; expired: boolean;
        openingToTen: number | null; dayTwoNet: number | null }[];
    };
  };
};

type SignalPhase = {
  start: string;
  end: string;
  clocks?: Record<string, string>;
  metrics: (SignalSummary & { field: string; horizon: number | null; clock?: string; mode: string;
    upMarket: SignalSummary; downMarket: SignalSummary })[];
};

const signalLabels: Record<string, string> = {
  ...qualityFields,
  residual_momentum: '回归残差动量',
  relative_momentum_20: '原始20日动量',
  earnings_acceleration: '利润同比增速变化',
  earnings_yoy: '利润同比',
  industry_momentum: '行业强度',
  industry_relative_momentum: '相对行业动量',
  amount_ratio_20: '成交额比',
  value_yield: '账面市值比',
  low_volatility: '低波动',
};

export type CrossCampaign = {
  state?: string;
  id: number;
  day: string;
  message: string;
  sourceJob?: number | null;
  parentDiscovery?: number | null;
  referenceJob?: number | null;
  studies: DailyStudy[];
  dailyWindow?: NonNullable<DiscoveryPlan['window']> & { sessions: number };
  discoveryPlan?: DiscoveryPlan;
  discovery?: DiscoveryEvidence | null;
};

function percent(value: number) {
  return (value > 0 ? '+' : '') + (100 * value).toFixed(2) + '%';
}

function drawdown(value?: number | null) {
  return value == null ? '—' : percent(-Math.abs(value));
}

function holdings(leg: ExecutionLeg) {
  const exposure = leg.meanExposure == null ? '缺估值' : (100 * leg.meanExposure).toFixed(1) + '%';
  const held = leg.averageTargetHeld == null ? '无可比目标' : leg.averageTargetHeld.toFixed(2);
  return exposure + ' / ' + held;
}

function signed(value?: number | null, points = false) {
  if (value == null) {
    return '—';
  }
  return <span className={value > 0 ? 'positive' : value < 0 ? 'negative' : undefined}>
    {points ? percent(value).slice(0, -1) : percent(value)}
  </span>;
}

function accountNote(study: DailyStudy) {
  const primary = study.versions.find(version => !version.control);
  if (study.replicatesControl) {
    return '复现原对照 · 仅回测';
  }
  if (!primary) {
    return study.review ? '仅回测' : '待评议';
  }
  if (primary.lifecycle && primary.lifecycle !== 'RUNNING') {
    return primary.status;
  }
  const plan = primary.plan;
  if (plan?.targetExecution && !plan.consumed) {
    return plan.day.slice(5) + ' 计划 · ' + plan.targets + ' 只目标';
  }
  const result = study.forward?.find(row => row.id === primary.id);
  return result ? result.day.slice(5) + ' 主账户 ' + percent(result.net) : '等待首个共同收盘';
}

export function ManagedComparisons({ campaigns, onAccount }: {
  campaigns: CrossCampaign[]; onAccount?: (id: number) => void;
}) {
  const [phase, setPhase] = useState<'development' | 'holdout'>('holdout');
  const [selected, selectJob] = useState<number>();
  const studies = campaigns.flatMap(batch => batch.studies.filter(study => study.portfolioAware)
    .map(study => ({ job: batch.id, study, sample: (study.dailyExecution ?? study.execution)?.[phase] })));
  if (!studies.length) {
    return null;
  }
  const active = studies.find(row => row.job === selected) ?? studies[0];
  const scale = Math.max(0.0001, ...studies.map(({ sample }) => {
    if (sample?.strategy.net == null || sample.control.net == null) {
      return 0;
    }
    return Math.abs(sample.strategy.net - sample.control.net);
  }));
  return <article className="rw-panel al-managed" aria-label="持仓策略整手回测">
    <header>
      <strong>持仓策略 · 整手回测</strong>
      <span>扣费后收益 · 差额单位为百分点</span>
      {studies.filter(({ study }) => study.variantStudy).map(({ job }) =>
        <a className="vc-link" key={job} href={'#cross-research-' + job}>单项改进对照 #{job} ↘</a>)}
      <div>{(['development', 'holdout'] as const).map(key =>
        <button key={key} aria-pressed={phase === key} onClick={() => setPhase(key)}>
          {key === 'holdout' ? '留出段' : '开发段'}
        </button>)}</div>
    </header>
    <div className="al-scroll al-studies"><table aria-label="持仓策略与同条件对照">
      <thead><tr>{['策略 / 区间', '本金 / 元', '策略收益', '对照收益', '较对照', '沪深 300', '较指数', '最大回撤',
        '平均仓位 / 实持目标数', '税费 / 元', '成交 / 笔', '独立模拟账户'].map(label => <th key={label}>{label}</th>)}</tr></thead>
      <tbody>{studies.map(({ job, study, sample }) => {
        const range = study[phase];
        const net = sample?.strategy.net;
        const gap = net != null && sample?.control.net != null ? net - sample.control.net : null;
        const excess = net != null && sample?.benchmark != null ? net - sample.benchmark : null;
        const dd = sample?.strategy.maximumDrawdown;
        const available = !!(sample?.contributions || study.forwardContributions);
        return <tr key={job + study.family} data-chosen={available ? active.job === job : undefined}
          onClick={event => {
            if (available && !(event.target as HTMLElement).closest('button, a')) {
              selectJob(job);
            }
          }}>
          <th scope="row">
            <div className="al-study-name">
              <a href={'#cross-research-' + job} title={study.name}>#{job} {study.name} ↘</a>
              {available && <button className="al-inspect" aria-pressed={active.job === job}
                aria-label={'查看研究 #' + job + ' 的收益归因'} onClick={() => selectJob(job)}>归因</button>}
            </div>
            {range && <small>{range.start} 至 {range.end} · {range.days} 日 · {study.dailyExecution ? '日线近似' : '五分钟撮合'}</small>}
            {study.revisionOf && <small>{study.revisionOf.trigger &&
              (study.revisionOf.trigger.kind === 'LEADER' ? study.revisionOf.trigger.label + '改进 · ' :
                study.revisionOf.trigger.kind === 'FORWARD' ? '模拟反馈迭代 · ' : '历史回测迭代 · ')}源自 #{study.revisionOf.job}
              {range && range.start <= study.revisionOf.through && ' · 与原研究区间重叠'}</small>}
          </th>
          <td>{sample?.capital.toLocaleString('zh-CN') ?? '—'}</td>
          <td><b>{signed(net)}</b>{net == null && <small>缺少整手估值</small>}</td><td>{signed(sample?.control.net)}</td>
          <td>{signed(gap, true)}
            {gap != null && <div className="al-gap" aria-hidden="true">
              <i style={{ width: Math.abs(gap) / scale * 50 + '%', [gap < 0 ? 'right' : 'left']: '50%',
                backgroundColor: gap < 0 ? 'var(--st-down)' : 'var(--st-up)' }} />
            </div>}
          </td>
          <td>{signed(sample?.benchmark)}</td><td>{signed(excess, true)}</td>
          <td>{drawdown(dd)}{sample && <small>对照 {drawdown(sample.control.maximumDrawdown)}</small>}</td>
          <td>{sample ? <>{holdings(sample.strategy)}<small>对照 {holdings(sample.control)}</small></> : '—'}</td>
          <td>{sample?.strategy.fees.toFixed(2) ?? '—'}{sample && <small>对照 {sample.control.fees.toFixed(2)}</small>}</td>
          <td>{sample?.strategy.fills ?? '—'}{sample && <small>对照 {sample.control.fills}</small>}</td>
          <td>{study.paperTier && <small data-paper-tier={study.paperTier} title={paperTierNote(study.paperTier, study.tierReasons)}>
            {paperTierLabels[study.paperTier]}
          </small>}{study.versions.map(version =>
            <button key={version.id} onClick={() => onAccount?.(version.id)} disabled={!onAccount}>
              {version.control ? '对照' : '主'} #{version.id} ↗
            </button>)}
            <small>{accountNote(study)}</small>
          </td>
        </tr>;
      })}</tbody>
    </table></div>
    {(active.sample?.contributions || active.study.forwardContributions || selected === active.job) &&
      <ManagedAttribution key={active.job + phase} job={active.job} name={active.study.name}
        phase={phase === 'holdout' ? '留出段' : '开发段'} history={active.sample?.contributions}
        forward={active.study.forwardContributions}
        unresolved={(active.sample?.strategy.unresolvedActionDays ?? 0) + (active.sample?.control.unresolvedActionDays ?? 0)} />}
  </article>;
}

function SignalEvidence({ data }: { data: DiscoveryEvidence }) {
  const rate = (value: number | null) => value == null ? '—' : percent(value);
  const correlation = (value: number | null) => value == null ? '—' : value.toFixed(3);
  return <>
    {([['开发段', data.development], ['留出段', data.holdout]] as const).map(([label, phase]) => phase && (
      <details key={label}>
        <summary>{label}因子诊断 · {phase.start} 至 {phase.end}</summary>
        <p>{phase.clocks
          ? '用开盘到开盘测量，周度、月度样本对齐下一次调仓。收益扣除同期沪深300，未计交易费。'
          : '次日开盘起算，扣除同期沪深300收益，未扣交易费。5、20、60日结果都须在各段内成熟。'}</p>
        <table aria-label={label + '因子诊断'}>
          <thead><tr>{['因子', '期限', '排序', 'IC／Rank IC', '有效日', '结果／信号', '低／中／高组', '高低差',
            '市场走强／走弱 Rank IC'].map(title => <th key={title}>{title}</th>)}</tr></thead>
          <tbody>{phase.metrics.map(row => <tr key={`${row.field}:${row.clock ?? row.horizon}:${row.mode}`}>
            <th>{signalLabels[row.field] ?? row.field}</th><td>{row.clock ? phase.clocks?.[row.clock] ?? row.clock : `${row.horizon} 日`}</td>
            <td>{row.mode === 'INDUSTRY' ? '行业内' : '全样本'}</td>
            <td>{correlation(row.ic)}／{correlation(row.rankIc)}</td><td>{row.icDays}</td>
            <td>{row.stocks}/{row.signals}</td><td>{row.buckets.map(rate).join('／')}</td><td>{rate(row.spread)}</td>
            <td>{correlation(row.upMarket.rankIc)}／{correlation(row.downMarket.rankIc)}</td>
          </tr>)}</tbody>
        </table>
      </details>
    ))}
    {data.a06 && <details>
      <summary>A06 条件反转 · {data.a06.start} 至 {data.a06.end}</summary>
      <p>冻结候选的开盘入场、三日到期。隔夜与盘中为费用前均值，末列为估算扣费均值。</p>
      <table aria-label="A06 候选收益拆分">
        <thead><tr>{['区间', '沪深300近5日', '样本', '隔夜', '盘中', '扣费'].map(title => <th key={title}>{title}</th>)}</tr></thead>
        <tbody>{data.a06.outcomes.map(row => <tr key={row.phase + row.market}>
          <th>{row.phase}</th><td>{row.market}</td><td>{row.n} 个候选 · {row.days} 日</td>
          <td>{rate(row.overnight)}</td><td>{rate(row.intraday)}</td><td>{rate(row.mean)}</td>
        </tr>)}</tbody>
      </table>
      {data.a06.regime && <>
        <p>A06 独立条件对照 · 过去五日市场非下跌才新增头寸 · 更新至 {data.a06.regime.asOf}</p>
        {data.a06.regime.historical.map(phase => <p key={phase.phase}>{phase.phase} · {phase.start} 至 {phase.end}
          {' · '}{phase.eligibleDays}/{phase.days} 日有符合条件的候选 · {phase.arms.map(arm =>
            `${arm.label} ${rate(arm.net)}（${arm.fills} 笔成交）`).join('／')}</p>)}
        {data.a06.regime.fresh.map(day => <p key={day.day}>{day.day} · {day.n} 个新候选 · 开盘至10点
          {' '}{rate(day.openingToTen)}（{day.priced10} 个有行情） · 两日 {day.expired
            ? `${rate(day.dayTwoNet)}（${day.matured} 个可估）` : '待到期'}</p>)}
      </>}
      {!!data.a06.matchedEntries?.length && <table aria-label="A06 已触发的配对入场">
        <thead><tr>{['区间', '沪深300近5日', '退出', '已触发入场', '配对样本', '延后扣费', '同样本开盘扣费'].map(title =>
          <th key={title}>{title}</th>)}</tr></thead>
        <tbody>{data.a06.matchedEntries.map(row => <tr key={[row.phase, row.market, row.mode, row.horizon].join(':')}>
          <th>{row.phase}</th><td>{row.market}</td><td>第 {row.horizon} 日开盘</td>
          <td>{row.mode === 'pullback' ? '回踩' : '价格确认'}</td><td>{row.n} 个 · {row.days} 日</td>
          <td>{rate(row.net)}</td><td>{rate(row.opening)}</td>
        </tr>)}</tbody>
      </table>}
    </details>}
  </>;
}

function DailyApproximation({ data }: { data: NonNullable<DailyStudy['dailyExecution']> }) {
  const rate = (value: number | null | undefined) => value == null ? '—' : percent(value);
  const missing = Object.keys(data.unavailableDates).length;
  const pooled = data.method === "TDX_DAILY_OPEN_TARGET_V2";
  return <>
    <p>{pooled ? "日线整手配平与剩余目标复核" : "日线可交易近似"} · 官方未复权开盘、整手、费用与滑点。每笔最多按前一日成交量的 1% 估算，
      开盘触及不利方向的估算涨跌停时不成交。{missing > 0 && `${missing} 日盘后包缺失。`}</p>
    <table aria-label={pooled ? "整手配平后日线回放" : "日线开盘整手回放"}>
      <thead><tr>{['区间／组合', '扣费收益', '最大回撤', '现金／沪深300', '平均股票仓位', '成交／报价／委托',
        '费用／元', '旧估值／公司行为待核', '平均目标权重偏离'].map(label => <th key={label}>{label}</th>)}</tr></thead>
      <tbody>{(['development', 'holdout'] as const).flatMap(phase => {
        const sample = data[phase];
        const label = phase === 'development' ? '开发段' : '留出段';
        return sample ? (['strategy', 'control'] as const).map(side => {
          const row = sample[side];
          return <tr key={phase + side}><th>{label} · {side === 'strategy' ? '策略' : '对照'}</th>
            <td>{rate(row.net)}</td><td>{drawdown(row.maximumDrawdown)}</td><td>0%／{rate(sample.benchmark)}</td>
            <td>{rate(row.meanExposure)}</td><td>{row.fills}/{row.observedOpening}/{row.requested}</td>
            <td>{row.fees.toLocaleString('zh-CN', { maximumFractionDigits: 2 })}</td>
            <td>{row.staleMarks}/{row.unresolvedActionDays}</td><td>{rate(row.meanDeviation)}</td></tr>;
        }) : [];
      })}</tbody>
    </table>
    {!!data.holdout?.strategy.completion && (["strategy", "control"] as const).map(side => {
      const result = data.holdout?.[side].completion;
      return result && <p key={side}>{side === "strategy" ? "策略" : "对照"} · 完成 {result.fullOrders} 笔
        · 部分 {result.partialOrders} 笔 · 未成 {result.unfilledOrders} 笔 · 次开盘重试 {result.retryOrders} 笔</p>;
    })}
    {!pooled && data.alignedSignal?.holdout && <p>留出期同权重、次日开盘分数仓位筛查 · 策略
      {' '}{rate(data.alignedSignal.holdout.net)} · 对照 {rate(data.alignedSignal.holdout.baseline)}</p>}
  </>;
}

export function CrossSectionResearch({ campaigns, onAccount }: {
  campaigns: CrossCampaign[];
  onAccount?: (id: number) => void;
}) {
  return <DailyResearchDesk campaigns={campaigns}>{(batch, study) => <>
    <p>{batch.day} · 研究 #{batch.id}{batch.sourceJob && ` · 沿用研究 #${batch.sourceJob} 源码`}{batch.parentDiscovery && ` · 复验研究 #${batch.parentDiscovery}`}{batch.referenceJob && ` · 参考研究 #${batch.referenceJob}`} · {batch.message}</p>
    {batch.discovery && <SignalEvidence data={batch.discovery} />}
    {study && <StudyReport batch={batch} study={study} onAccount={onAccount} />}
  </>}</DailyResearchDesk>;
}

function StudyReport({ batch, study, onAccount }: {
  batch: CrossCampaign; study: DailyStudy; onAccount?: (id: number) => void;
}) {
  return <>
    {study.replicatesControl && <p>两段的决策均与原研究对照组一致。保留为复验，不重复开设模拟账户。</p>}
    {study.revisionOf?.trigger && <p>Astra 根据截至 {study.revisionOf.trigger.through} 的
      {study.revisionOf.trigger.kind === 'LEADER' ? '两段回测表现进行' + study.revisionOf.trigger.label + '改进，仅作研究' :
        study.revisionOf.trigger.kind === 'FORWARD' ? '模拟账户反馈自动迭代' : '历史回测自动迭代'}，原主策略独立运行作对照。</p>}
    {study.revisionOf && <p>独立迭代自研究 #{study.revisionOf.job}
      {study.revisionOf.version && ` · 版本 #${study.revisionOf.version}`} · {study.revisionOf.comparison}
      {' · 原研究截至 '}{study.revisionOf.through}
      {study.holdout && study.holdout.start <= study.revisionOf.through && '，留出段与原研究有重叠'}</p>}
    <div className="dr-method">
      <p><b>研究假设</b>{study.hypothesis}</p>
      <p><b>证伪条件</b>{study.falsifier}</p>
      <p><b>原始方法</b>{study.originalMethod} {study.source && <a href={study.source} target="_blank" rel="noreferrer">原始论文</a>}</p>
      <p><b>本地适配</b>{study.adaptation}</p>
      <p><b>对照组</b>{study.controlDescription}</p>
    </div>
    {study.funding && <p>虚拟研究本金 {study.funding.amount.toLocaleString('zh-CN')} 元 · {study.funding.reason}</p>}
    {study.paperTier ? <p><b data-paper-tier={study.paperTier}>{paperTierLabels[study.paperTier]}</b>
      {' · '}{paperTierNote(study.paperTier, study.tierReasons)}主策略与对照分别记账。</p> :
      !!study.tierReasons?.length && <p>仅历史回测 · {study.tierReasons.join('、')}</p>}
    {study.selection &&
      <DatedStockSelection selection={study.selection} job={batch.id} family={study.family}
        fiveMinuteExecution={!!study.validation} />}
    {study.error && <p>{study.error}</p>}
    {study.notice && <p>{study.notice}</p>}
    {study.review && <p>留出评议 · {study.review}</p>}
    {study.supplementalReview && <p>补充评议 · {study.supplementalReview}</p>}
    {study.holdout && <>
      <p>{study.portfolioAware ? '决策使用整手成交后的现金和持仓。下表按同一批决策估算可分割仓位收益，整手扣费结果见下方回放。'
        : study.labelClock || study.selection ? '信号筛查在次日开盘调整可分割仓位，计入比例成本。'
        : '历史信号筛查采用滞后一日收盘、可分割仓位及比例成本。'}</p>
      <table>
        <thead><tr>{['区间', '日期', '最大截面', '估算扣费收益', study.portfolioAware ? '对照收益' : '去掉因子后', '沪深 300', '最大回撤', '日波动率（策略／对照）', '沿用旧价次数'].map(label =>
          <th key={label}>{label}</th>)}</tr></thead>
        <tbody>{([['开发段', study.development], ['留出段', study.holdout]] as const).map(([label, row]) => row && <tr key={label}>
          <th>{label}</th><td>{row.start} 至 {row.end} · {row.days} 日</td><td>{row.maxStocks} 只</td>
          <td>{percent(row.net)}</td><td>{percent(row.baseline)}</td><td>{percent(row.benchmark)}</td>
          <td>{drawdown(row.maximumDrawdown)}</td>
          <td>{row.dailyVolatility == null || row.baselineDailyVolatility == null ? '—' :
            (100 * row.dailyVolatility).toFixed(2) + '%／' + (100 * row.baselineDailyVolatility).toFixed(2) + '%'}</td>
          <td>{row.carriedMarks}</td>
        </tr>)}</tbody>
      </table>
    </>}
    {study.dailyExecution && <DailyApproximation data={study.dailyExecution} />}
    {study.targetExecution && <DailyApproximation data={study.targetExecution} />}
    {study.nextHypothesis && <p>下一轮 · {study.nextHypothesis}{study.followupJob && ` · 研究 #${study.followupJob}`}</p>}
    {study.execution?.holdout && <>
      <p>可执行回放使用次日首根未复权五分钟行情、整手和实际模拟费率。缺报价与未核验公司行为单列。</p>
      <table aria-label="整手可执行回放">
        <thead><tr>{['区间／组合', '扣费收益', '日波动率', '成交', '费用 / 元', '开盘报价覆盖', '沿用旧价', '公司行为未核验', '平均目标偏离'].map(label =>
          <th key={label}>{label}</th>)}</tr></thead>
        <tbody>{([['开发段', study.execution.development], ['留出段', study.execution.holdout],
          ['补核行情后的留出段', study.quoteAudit]] as const)
          .flatMap(([label, sample]) => sample ? (['strategy', 'control'] as const).map(side => {
            const row = sample[side];
            const vol = side === 'strategy' ? sample.dailyVolatility : sample.baselineDailyVolatility;
            return <tr key={label + side}>
              <th>{label} · {side === 'strategy' ? '策略' : '对照'}</th>
              <td>{row.net == null ? '缺可用行情' : percent(row.net)}</td>
              <td>{vol == null ? '—' : (100 * vol).toFixed(2) + '%'}</td><td>{row.fills}</td>
              <td>{row.fees.toLocaleString('zh-CN', { maximumFractionDigits: 2 })}</td>
              <td>{row.observedOpening}/{row.requested}</td><td>{row.staleMarks}</td>
              <td>{row.unresolvedActionDays}</td>
              <td>{row.meanDeviation == null ? '—' : (100 * row.meanDeviation).toFixed(2) + '%'}</td>
            </tr>;
          }) : [])}</tbody>
      </table>
    </>}
    {study.octoberAttribution && <details>
      <summary>{study.octoberAttribution.start} 至 {study.octoberAttribution.end} · 重放归因</summary>
      {(['strategy', 'control'] as const).map(side => {
        const report = study.octoberAttribution!;
        const row = report[side];
        return <p key={side}>{side === 'strategy' ? '策略' : '对照'}扣费 {row.net == null ? '—' : percent(row.net)}
          {' · 行业贡献 '}{row.industries.slice(0, 3).map(item => `${item.key} ${percent(item.contribution)}`).join('／')}
          {' · '}{row.carriedMarks} 次沿用估值{!report.reproduced[side] && ' · 全期重放与原归档存在行情版本差异'}</p>;
      })}
    </details>}
    {study.versions.map(version => <p key={version.id}>
      <button onClick={() => onAccount?.(version.id)}>
        {version.capital.toLocaleString('zh-CN')} 元{version.control ? '对照' : '模拟'}账户 #{version.id}
      </button>
      {' '}{version.status}
      {version.plan?.targetExecution ? <span> · {version.plan.day} 冻结 {version.plan.targets} 只目标
        · {version.plan.consumed ? '开盘窗口已结束' : '待开盘按整手计算委托'}</span>
        : version.plan && <span> · {version.plan.day} 冻结 {version.plan.orders} 笔委托
        · {version.plan.belowLot} 只预算不足一手 · {version.plan.missingRaw} 只缺未复权收盘</span>}
      {version.exposure && <span> · 实持目标 {version.exposure.targetHeld}/{version.exposure.targetCount}
        · {version.exposure.stale ? `缺 ${version.exposure.stale} 只估值` : `权重偏离 ${(100 * version.exposure.deviation).toFixed(2)}%`}</span>}
    </p>)}
    {!!study.versions.length && (study.forward?.length ? study.forward.map(row => <p key={row.id}>
      #{row.id} · {row.day} · {row.days} 个共同收盘日 · 扣费收益 {percent(row.net)}
      {row.excess != null && ' · 较沪深 300 ' + percent(row.excess).slice(0, -1) + ' 个百分点'}
    </p>) : <p>{study.versions.length > 1 ? '等待对照账户的首个共同收盘。' : '等待前向账户的首个有效收盘。'}</p>)}
  </>;
}
