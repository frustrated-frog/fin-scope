import { useState, useEffect } from 'react';
import { api } from '../../shared/api/client';
import { TerminalSeries } from './TerminalSeries';
import './AlphaResearch.css';
import { AlphaMechanisms, type MechanismStudy, type AccountFeedback } from './AlphaMechanisms';
import { CrossSectionResearch, ManagedComparisons, type CrossCampaign } from './CrossSectionResearch';


type Order = {
  name: string;
  sector: string;
  code: string;
  available: string;
  side: string;
  quantity?: number;
  price?: number;
  fee?: number;
  note: string;
  reason?: string;
};
type Row = {
  key: string;
  capital: number;
  label: string;
  curve: { day: string; net: number; index: number; weight: number }[];
  orders: Order[];
  net: number;
  excess: number;
  dd: number;
  fees: number;
  fills: number;
  stale: number;
  open: number;
};
type Study = { results: Record<string, Row[]>; gates: Record<string, string[]> };
type Book = {
  cash: number;
  positions: Record<string, { lots: [string, number][]; mark: number; sector: string; entry: number }>;
};
type Opening = Record<'ai' | 'hold', { orders: Order[]; book: Book }>;
type Daily = Study & {
  executionMethod?: string;
  spec: {
    source?: string;
    prediction?: string;
    falsifier?: string;
    comparison?: string;
    title: string;
    formula: string;
    rationale: string;
    stop: number;
    days: number;
  };
  date: string;
  enabled?: string;
  missed?: string[];
  plan?: { day: string; stamp: string; matched?: string; accounts: Opening; settlement?: Opening };
};
type Account = {
  id: number;
  at: string;
  fees: number;
  capital: number;
  net: number;
  pool: number;
  fills: number;
  stocks: { code: string; net: number; min: number; held: boolean; rejected?: string[] }[];
};
type PythonResearch = {
  dynamicUniverse?: boolean;
  id: number;
  day: string;
  state: string;
  message: string;
  direction?: { mechanism: string; hypothesis: string; falsifier: string; comparison: string; baseVersion?: number };
  source?: { title: string; url?: string };
  enrollment?: string;
  funding?: { amount: number; reason: string };
  versions: { id: number; capital: number; started?: string; lifecycle?: string }[];
  forward?: { id: number; day: string; days: number; net: number; excess: number | null }[];
  pair: { capital: number; net: number | null; excess: number | null; improvement?: number | null; drawdown: number; fees: number; fills: number; closes: number }[];
};
type ObservedReplay = {
  net: number; benchmark: number; fills: number; matchedFills: number; actualFills: number;
  equityFrames: number; scoreFrames: number; averageExposure: number;
  attribution: { exposure: number; selection: number; tradeToMark: number; fees: number; residual: number };
  trading?: { openToMark?: number; openingSlippage?: number };
};
type QualityGroup = { key: string; roe: number; value: number; difference: number };
type RankEvidence = { frames: number; days: number; rows: number; rankIC: number | null; topSpread: number | null };
type ReplayMetrics = { net: number | null; fills: number; fees: number; averageExposure?: number; meanExposure?: number | null };
type EntryAllocation = ReplayMetrics & { rankLimit: number; holdingLimit: number; budgetWeight: number;
  holdingsMean: number; concentration: number | null; capital: number };
type HoldingAudit = { days: number; stockExposure: number; controlExposure: number; targetDrift: number; peerDrift: number };
type HorizonMetrics = {
  days: number; measured: number; withUnsold: number; icDays: number;
  gross: number | null; net: number | null; session: number | null; poolExcess: number | null; rankIC: number | null;
};
type PortfolioArm = {
  capital: number; count: number; hold: number; method: string; pooled: boolean; net: number; drawdown: number;
  fees: number; turnover: number; realized: number; unrealized: number; fills: number; cash: number; receivable: number;
  meanExposure: number | null; positions: number; blocked: Record<string, number>;
  curve: { day: string; equity: number; exposure: number; stale: number }[];
};
type AllocationPair = {
  capital: number; count: number; hold: number; pooled: boolean; net: number; netYuan: number;
  gross: number; feeSaving: number; stocks: [string, number][]; rounding: number;
};
type PortfolioStudy = {
  pairs?: AllocationPair[];
  terms: { counts: number[]; capitals: number[]; hold_days: number[]; signal_clock: string; exit_clock: string; exposure: number };
  rankings: Record<string, [string, number][]>; arms: PortfolioArm[];
};
type HorizonStudy = {
  portfolios?: PortfolioStudy;
  start: string; end: string; selected: number; signalDays: number; budget: number;
  rows: { label: string; available: HorizonMetrics; common: HorizonMetrics }[];
};
type RevisionArm = { equity: number; net: number; fees: number; fills: number };
type RevisionStudy = {
  start: string; knownAt: string; points: number; slots: number; capital: number; scorePairs: number;
  changedScores: number; recordedMatches: number; changedRanks: number; changedMembers: number;
  changedBuys: number; changedFills: number;
  arms: Record<string, RevisionArm>;
  accountReplay?: { status: string; matched?: number; points?: number; initialCash?: number; initialEquity?: number;
    initialHoldings?: number; changedBuys?: number; changedFills?: number; arms?: Record<string, RevisionArm> };
};
type ExistingStudy = {
  horizons?: HorizonStudy | null;
  revisions?: RevisionStudy | null;
  key: string;
  title: string;
  start?: string;
  end?: string;
  benchmarkLabel?: string;
  arms: { label: string; net: number | null; fees: number; fills: number; control?: number | null; benchmark: number | null }[];
  net?: number;
  fills?: number;
  topContribution?: number;
  reconciliation?: number;
  observed?: { points: number; actual: number; archivedScores: ObservedReplay; original: ObservedReplay; minimumHold: ObservedReplay;
    inputAudit?: { scoreValues: number; matchedValues: number; topRankFrames: number; differentMarks: number;
      markedPrices: number; capturedFrames: number; capturedScoreMatches: number };
    comparisons?: Record<string, ReplayMetrics>; scoreEvidence?: RankEvidence;
    minuteArchives?: { status: string; overlap?: number; differentVolume?: number; differentClose?: number;
      medianRelativeVolumeDifference?: number; volumeNearHundredfold?: number;
      offsets?: Record<string, { compared: number; samePrices: number; sameVolumes: number }> } | null;
    allocations?: { arms: Record<string, EntryAllocation>; matchedSamples: number; sampleCount: number;
      sampleMedian: number | null; low: number | null; high: number | null; budgetWeights: number[] };
    missedEntry?: Record<string, { count: number; labeled: number; mean: number | null }>;
  } | null;
  matchedSample?: { rows: number; partialExitRows: number } | null;
  morningExits?: Record<string, { start: string; end: string; results: Record<string, {
    net: number; dd: number; fees: number; fills: number;
  }> }> | null;
  qualityAttribution?: { decisions: number; leverage: string; unallocated: number; unverifiedActions: number[];
    industries: QualityGroup[]; sizes: QualityGroup[]; roeHistory: QualityGroup[] };
  rankEvidence?: { coverage: Record<string, { rows: number; blocked: number; partial: number }>;
    rows: Record<string, Record<string, RankEvidence>>;
    rankingMatches: Record<string, { days: number; full: number; topThree: number }>;
    selected?: Record<string, { chosen: number; measured: number; gross: number | null; net: number | null;
      positive: number | null; poolExcess: number | null }> } | null;
  roeVariants?: { coverage: { day: string; original: number; matched: number; matchedWeight: number }[];
    results: Record<string, Record<string, ReplayMetrics & { unresolvedActionDays: number; holdingsAudit?: HoldingAudit }>> };
};
type MinuteSlot = { at: string; polls: number; lateBatches: number;
  batch: { phase: string; latest: string | null; current: number | null; requested: number | null;
    fetchAt: string | null; evaluateAt: string | null; completeAt: string | null;
    account: { outcome: string; quotesReady?: string | null; evaluating?: string | null; finished: string } | null } | null;
  decision: { reason: string | null; signals: number; fills: number; rejected: Record<string, number>; fees: number;
    readyAt: string | null; late: boolean | null; equity: number; netChange: number | null; previousAt: string | null } | null };

type Report = {
  ridgeForward?: { id: number; started: string; firstSession: string; capital: number; latest: string | null;
    commonCloses: number; commonAt: string | null; spread: number | null; arms: {
      method: string; equity: number; cash: number; positions: number; fills: number; fees: number;
    }[] } | null;
  existingStudies?: ExistingStudy[];
  momentumForward?: { id: number; started: string; commonCloses: number; day?: string; net?: number;
    control?: number; benchmark?: number };
  capitalForward?: { day: string | null; closes: number; arms: { id: number; capital: number; status: string;
    net?: number; exposure?: number; fills?: number; belowLot?: number }[];
    session?: { day: string; at: string; common: number; sameInput: number; pricedIntervals: number;
      arms: { id: number; averageExposure: number; attempts: number; fillRate: number | null; fees: number;
        selectionPnl: number | null }[] } | null } | null;
  minuteAudit?: { day: string; snapshots: number; nextDay: string | null;
    quoteVersions: { bars: number; priceRevisions: number; volumeRevisions: number };
    missing: { at: string; laterAt: string | null; symbols: number }[];
    polls: { runs: number; complete: number; timedOut: number };
    slots?: MinuteSlot[];
    missed: { code: string; attempts: number; budget: number; oneLot: number | null; shortfall: number | null;
      throughClose: number | null; nextExit: number | null }[];
    ridge: { fills: number; gross: number; entryFees: number; flatExitFees: number; flatPriceCost: number } | null;
  } | null;
  crossResearch?: CrossCampaign[];
  pythonResearch?: PythonResearch[];
  status: { date?: string; state?: string };
  dates: string[];
  active?: string[];
  baseline: (Study & { coverage: Record<string, number[]> }) | null;
  revised?: Report['baseline'];
  quality?: Study;
  mechanisms?: MechanismStudy;
  feedback?: AccountFeedback[];
  daily: Daily | null;
  accounts: Account[];
};
const percent = (v: number) => (v > 0 ? '+' : '') + (100 * v).toFixed(2) + '%';
const points = (v: number) => percent(v).slice(0, -1);
const tint = (v: number) => (v > 0 ? 'positive' : v < 0 ? 'negative' : '');
const cash = (v: number) => v.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const availablePercent = (v: number | null | undefined) => v == null ? '—' : percent(v);
const signedCash = (v: number | null) => v == null ? '—' : (v > 0 ? '+' : '') + cash(v);
const clock = (timestamp: string | null) => timestamp?.slice(11, 19) ?? '—';

function CapitalForward({ result, open }: { result: NonNullable<Report['capitalForward']>; open?: (id: number) => void }) {
  return <details><summary>同规则本金对照</summary>
    <p>{result.closes ? `${result.day} · ${result.closes} 个共同收盘` : '等待首个共同收盘'}</p>
    <table><thead><tr>{['账户', '本金／元', '扣费收益', '股票仓位', '成交', '不足一手'].map(t => <th key={t}>{t}</th>)}</tr></thead>
      <tbody>{result.arms.map(arm => <tr key={arm.id}><th><button onClick={() => open?.(arm.id)}>#{arm.id}</button></th>
        <td>{cash(arm.capital)}</td><td>{availablePercent(arm.net)}</td><td>{availablePercent(arm.exposure)}</td>
        <td>{arm.fills ?? '—'}</td><td>{arm.belowLot ?? '—'}</td></tr>)}</tbody></table>
    {result.session && <>
      <p>{result.session.day} 截至 {clock(result.session.at)}，共同决策 {result.session.common} 次，同行情窗口 {result.session.sameInput} 次。
        {' '}持仓相对收益使用 {result.session.pricedIntervals} 段连续五分钟，以期初等额股仓对照池内等权，按收盘估值计算。</p>
      <table><thead><tr>{['账户', '平均股仓', '撮合次数', '成交率', '费用／元', '同仓位持仓相对损益／元'].map(t => <th key={t}>{t}</th>)}</tr></thead>
        <tbody>{result.session.arms.map(arm => <tr key={arm.id}><th>#{arm.id}</th><td>{percent(arm.averageExposure)}</td>
          <td>{arm.attempts}</td><td>{availablePercent(arm.fillRate)}</td><td>{cash(arm.fees)}</td>
          <td className={arm.selectionPnl == null ? '' : tint(arm.selectionPnl)}>{signedCash(arm.selectionPnl)}</td></tr>)}</tbody></table>
    </>}
  </details>;
}

const pollPhases: Record<string, string> = { SELECTING: '选择订阅', FETCHING: '请求行情', EVALUATING: '行情已汇总', COMPLETE: '轮询完成', FAILED: '轮询异常' };
const accountOutcomes: Record<string, string> = { NO_FRESH_BAR: '没有可用当期行情', WAITING_FOR_QUOTES: '等待更多报价',
  IN_PROGRESS: '上一轮账户计算中', ALREADY_PROCESSED: '该时点已处理', WAITING_FOR_ACTIONS: '等待核验公司行为',
  STRATEGY_ERROR: '策略运行失败', REVISION_CONFLICT: '账户状态已变更', COMMITTED: '决策已入账' };

function MinuteTimeline({ slots }: { slots: MinuteSlot[] }) {
  return <details><summary>逐五分钟对账 · {slots.filter(row => row.decision).length}/{slots.length} 个账本点位</summary>
    <p>净值变动从上一笔实际估值算起，并含本段已扣费用。出现漏点时，该变动可跨多个五分钟。</p>
    <table><thead><tr>{['应到', '共同轮询', '决策', '信号／成交／未成', '费用／元', '扣费净值变动／元'].map(t => <th key={t}>{t}</th>)}</tr></thead>
      <tbody>{slots.map(({ at, polls, lateBatches, batch, decision }) => <tr key={at}>
        <th>{at}</th>
        <td title={batch ? `开始请求 ${clock(batch.fetchAt)}，全批行情汇总 ${clock(batch.evaluateAt)}，轮询结束 ${clock(batch.completeAt)}` : undefined}>
          {batch ? <>{pollPhases[batch.phase]} · {polls} 轮{lateBatches > 0 && `，整批迟到 ${lateBatches} 轮`}
            {batch.current != null && `，当期 ${batch.current}/${batch.requested ?? '—'} 只`}
            {batch.latest && `，最新 ${clock(batch.latest)}`}</> : '无当轮日志'}
        </td>
        <td title={batch?.account?.evaluating ? `本账户报价等待结束 ${clock(batch.account.quotesReady ?? null)}，开始计算 ${clock(batch.account.evaluating)}，完成 ${clock(batch.account.finished)}` : undefined}>{decision ? <>{clock(decision.readyAt)}{decision.late && ' · 晚于下一根收线'}
          {!decision.signals && ` · ${decision.reason || '无新信号'}`}</> : batch?.account ? accountOutcomes[batch.account.outcome] : '无账本点位'}</td>
        <td title={decision && Object.entries(decision.rejected).map(([reason, count]) => `${reason} ${count} 笔`).join('，') || undefined}>
          {decision ? `${decision.signals}／${decision.fills}／${Object.values(decision.rejected).reduce((total, count) => total + count, 0)}` : '—'}</td>
        <td>{decision ? cash(decision.fees) : '—'}</td>
        <td title={decision?.previousAt ? `上一估值 ${decision.previousAt.slice(0, 16).replace('T', ' ')}，当前净值 ¥${cash(decision.equity)}` : undefined}
          className={decision?.netChange == null ? '' : tint(decision.netChange)}>{signedCash(decision?.netChange ?? null)}</td>
      </tr>)}</tbody></table>
  </details>;
}

function MinuteAudit({ result }: { result: NonNullable<Report['minuteAudit']> }) {
  const q = result.quoteVersions;
  return <details><summary>分钟执行核验 · {result.day}</summary>
    <p>{result.snapshots} 个决策快照，{q.bars} 条不同证券和时点组合。其中价格后来变动 {q.priceRevisions} 条，成交量变动 {q.volumeRevisions} 条。</p>
    {result.polls.runs > 0 && <p>共同轮询完成 {result.polls.complete}/{result.polls.runs} 次，报价批次截止时仍等待 {result.polls.timedOut} 次证券请求。</p>}
    {result.slots && result.slots.length > 0 && <MinuteTimeline slots={result.slots} />}
    {result.missing.length > 0 && <table><thead><tr><th>漏点</th><th>首次后续观测</th><th>覆盖股票</th></tr></thead>
      <tbody>{result.missing.map(row => <tr key={row.at}><th>{row.at}</th><td>{row.laterAt?.slice(11, 19) ?? '—'}</td><td>{row.symbols}</td></tr>)}</tbody></table>}
    {result.missed.length > 0 && <table><thead><tr>{['不足一手股票', '委托次数', '首次预算／元', '含费一手／元', '预算差额／元', '至收盘毛收益', '次日扣费估测'].map(t =>
      <th key={t}>{t}</th>)}</tr></thead><tbody>{result.missed.map(row => <tr key={row.code}>
        <th>{row.code}</th><td>{row.attempts}</td><td>{cash(row.budget)}</td><td>{row.oneLot == null ? '—' : cash(row.oneLot)}</td>
        <td>{row.shortfall == null ? '—' : cash(row.shortfall)}</td><td>{availablePercent(row.throughClose)}</td>
        <td>{row.nextExit == null ? '待有效次日行情' : percent(row.nextExit)}</td></tr>)}</tbody></table>}
  </details>;
}

function MomentumObserved({ result }: { result: NonNullable<ExistingStudy['observed']> }) {
  const { original, minimumHold, archivedScores, inputAudit, comparisons, scoreEvidence } = result;
  return <details>
    <summary>按实际决策时点复放</summary>
    <p>{result.points} 个时点，原账本 {percent(result.actual)}。按原决策记录重放，逐笔匹配 {original.matchedFills}/{original.actualFills} 笔成交，
      {' '}逐点净值匹配 {original.equityFrames}/{result.points}。归档行情重算评分一致 {archivedScores.scoreFrames}/{result.points}，扣费 {percent(archivedScores.net)}。</p>
    <p>同期股票池等权 {percent(original.benchmark)}。金额列合计为相对等权池的收益差。</p>
    {inputAudit && <p>归档个股评分一致 {inputAudit.matchedValues}/{inputAudit.scoreValues}，前列次序一致 {inputAudit.topRankFrames}/{result.points}。
      {' '}已记录持仓估值有 {inputAudit.differentMarks}/{inputAudit.markedPrices} 项与归档价格不同。
      {' '}精确输入重算 {inputAudit.capturedScoreMatches}/{inputAudit.capturedFrames || '—'} 个决策时点。</p>}
    <table><thead><tr>{['版本', '扣费收益', '平均仓位', '敞口差／元', '持仓选择／元', '成交至估值／元', '费用贡献／元', '对账差／元'].map(label =>
      <th key={label}>{label}</th>)}</tr></thead><tbody>
      {([['原规则', original], ['最短持有', minimumHold]] as const).map(([label, row]) => <tr key={label}>
        <th>{label}</th><td>{percent(row.net)}</td><td>{percent(row.averageExposure)}</td>
        <td>{cash(row.attribution.exposure)}</td><td>{cash(row.attribution.selection)}</td><td>{cash(row.attribution.tradeToMark)}</td>
        <td>{cash(row.attribution.fees)}</td><td>{cash(row.attribution.residual)}</td>
      </tr>)}
    </tbody></table>
    {original.trading && <p>原规则的成交至估值差包含开盘至估值变化 {cash(original.trading.openToMark ?? 0)} 元、滑点 {cash(original.trading.openingSlippage ?? 0)} 元。</p>}
    {scoreEvidence && <p>原评分与最早次日可卖窗口的毛收益 Rank IC {scoreEvidence.rankIC?.toFixed(3) ?? '—'}，
      {' '}{scoreEvidence.frames} 个截面、{scoreEvidence.days} 个信号日。</p>}
    {comparisons && <ReplayComparison rows={Object.entries(comparisons)} />}
    {result.minuteArchives && <details><summary>两套分钟档案核验</summary>
      {!result.minuteArchives.offsets ? <p>{result.minuteArchives.status}</p> : <>
        <p>{result.minuteArchives.overlap} 条同期记录，收盘价不同 {result.minuteArchives.differentClose} 条，成交量不同
          {' '}{result.minuteArchives.differentVolume} 条。成交量差中位数 {availablePercent(result.minuteArchives.medianRelativeVolumeDifference)}，
          接近 100 倍或其倒数 {result.minuteArchives.volumeNearHundredfold} 条。</p>
        <table><thead><tr><th>隔夜档案偏移／分</th><th>可比记录</th><th>开高低收全一致</th><th>成交量一致</th></tr></thead>
          <tbody>{Object.entries(result.minuteArchives.offsets).sort(([a], [b]) => +a - +b).map(([offset, row]) => <tr key={offset}>
            <th>{offset}</th><td>{row.compared}</td><td>{row.samePrices}</td><td>{row.sameVolumes}</td></tr>)}</tbody></table>
      </>}
    </details>}
    {result.allocations && <AllocationBreakdown result={result.allocations} missed={result.missedEntry} />}
  </details>;
}

function AllocationBreakdown({ result, missed }: {
  result: NonNullable<NonNullable<ExistingStudy['observed']>['allocations']>;
  missed?: NonNullable<ExistingStudy['observed']>['missedEntry'];
}) {
  return <details><summary>候选、持仓和资金拆分</summary>
    <table><thead><tr>{['配置', '本金／元', '候选上限', '持仓上限', '单股预算', '平均持股', '平均仓位', '集中度 HHI', '扣费收益'].map(
      label => <th key={label}>{label}</th>)}</tr></thead>
      <tbody>{Object.entries(result.arms).map(([label, row]) => <tr key={label}><th>{label}</th><td>{cash(row.capital)}</td>
        <td>{row.rankLimit}</td><td>{row.holdingLimit}</td><td>{percent(row.budgetWeight)}</td><td>{row.holdingsMean.toFixed(2)}</td>
        <td>{availablePercent(row.averageExposure)}</td><td>{row.concentration?.toFixed(3) ?? '—'}</td><td>{availablePercent(row.net)}</td></tr>)}</tbody></table>
    <p>同本金整手等额抽样采用 {result.budgetWeights.map(weight => percent(weight)).join('／')} 单股预算。平均仓位差不超过 5 个百分点、
      平均持股差不超过 0.5 只的对照有 {result.matchedSamples}/{result.sampleCount} 组。
      {result.sampleMedian != null && `扣费收益中位数 ${percent(result.sampleMedian)}，区间 ${availablePercent(result.low)} 至 ${availablePercent(result.high)}。`}</p>
    {missed && <table><thead><tr><th>买入结果</th><th>记录</th><th>可观察收益</th><th>次日可卖窗口毛收益</th></tr></thead>
      <tbody>{Object.entries(missed).map(([label, row]) => <tr key={label}><th>{label}</th><td>{row.count}</td><td>{row.labeled}</td>
        <td>{availablePercent(row.mean)}</td></tr>)}</tbody></table>}
  </details>;
}

function ReplayComparison({ rows }: { rows: [string, ReplayMetrics][] }) {
  return <table><thead><tr>{['实验', '扣费收益', '平均仓位', '费用／元', '成交'].map(label => <th key={label}>{label}</th>)}</tr></thead>
    <tbody>{rows.map(([name, row]) => {
      const exposure = row.averageExposure ?? row.meanExposure;
      return <tr key={name}><th>{name}</th><td>{row.net == null ? '—' : percent(row.net)}</td>
        <td>{exposure == null ? '—' : percent(exposure)}</td><td>{cash(row.fees)}</td><td>{row.fills}</td></tr>;
    })}</tbody></table>;
}

function HorizonComparison({ study }: { study: HorizonStudy }) {
  const [scope, selectScope] = useState<'common' | 'available'>('common');
  return <details open><summary>同一批尾盘选股，收益在哪个时段兑现？</summary>
    <div className="al-signal-controls"><span>{study.start} 至 {study.end} · {study.signalDays} 个信号日 · {study.selected} 次入选</span>
      <label>比较样本 <select value={scope} onChange={e => selectScope(e.target.value === 'available' ? 'available' : 'common')}>
        <option value="common">所有期限共同样本</option><option value="available">各期限可测样本</option>
      </select></label></div>
    <table><thead><tr>{['退出窗口', '入选可测／天数', '毛收益', '退出日盘中毛收益', '扣费收益', '较候选池／百分点', 'Rank IC／有效日', '有未卖余股'].map(h => <th key={h}>{h}</th>)}</tr></thead>
      <tbody>{study.rows.map(row => {
        const m = row[scope];
        return <tr key={row.label}><th>{row.label}</th><td>{m.measured}／{m.days}</td><td>{availablePercent(m.gross)}</td>
          <td>{availablePercent(m.session)}</td><td className={tint(m.net ?? 0)}>{availablePercent(m.net)}</td>
          <td className={tint(m.poolExcess ?? 0)}>{m.poolExcess == null ? '—' : points(m.poolExcess)}</td>
          <td>{m.rankIC?.toFixed(3) ?? '—'}／{m.icDays}</td><td>{m.withUnsold}</td></tr>;
      })}</tbody></table>
    <p>14:45 按当时得分选前三，每只预算 ¥{cash(study.budget)}，14:50 开盘模拟买入。扣费收益按单笔实际投入计算，先在日内等权，再跨日平均。
      收盘毛收益按收盘价，收盘退出按最后五分钟开盘撮合，未卖余股按收盘估值。候选池采用同日、同期限、相同成本口径。</p>
  </details>;
}

const portfolioMethods: Record<string, string> = { EQUAL: '等权', SCORE: '评分权重', INVERSE_VOL: '逆波动率', RISK_BUDGET: '风险平价', MIN_VARIANCE: '最小方差' };

function RidgeForward({ result, open }: { result: NonNullable<Report['ridgeForward']>; open?: (id: number) => void }) {
  return <details open><summary>前向模拟 · 评分权重与等权</summary>
    <p><button onClick={() => open?.(result.id)}>模拟账户 #{result.id} ↗</button>　各 {cash(result.capital)} 元 ·
      {' '}{result.firstSession} 起 · 每日同选前三只 · 三个交易日后开盘退出 · 整手分配剩余预算</p>
    <table><thead><tr>{['配置方法', '权益／元', '现金／元', '持仓／只', '累计成交／笔', '累计税费／元'].map(h => <th key={h}>{h}</th>)}</tr></thead>
      <tbody>{result.arms.map(r => <tr key={r.method}><th>{portfolioMethods[r.method]}</th><td>{cash(r.equity)}</td>
        <td>{cash(r.cash)}</td><td>{r.positions}</td><td>{r.fills}</td><td>{cash(r.fees)}</td></tr>)}</tbody></table>
    <p>{result.latest ? '最近估值 ' + result.latest.slice(0, 16).replace('T', ' ') : '已登记，等待首个交易时点'} ·
      {' '}{result.spread == null ? '等待首个行情完整的共同收盘' :
        result.commonAt?.slice(0, 10) + ' · ' + result.commonCloses + ' 个共同收盘 · 扣费收益差 ' + points(result.spread) + ' 个百分点'}</p>
  </details>;
}

function PortfolioComparison({ study }: { study: PortfolioStudy }) {
  const { terms } = study;
  const [capital, setCapital] = useState(terms.capitals[0]);
  const [count, setCount] = useState(terms.counts[terms.counts.length - 1]);
  const [hold, setHold] = useState(terms.hold_days[0]);
  const [pooled, setPooled] = useState(false);
  const [selectedDay, setDay] = useState(Number.MAX_SAFE_INTEGER);
  const arms = study.arms.filter(r => r.capital === capital && r.count === count && r.hold === hold && r.pooled === pooled);
  const pairs = (study.pairs ?? []).filter(r => r.count === count);
  const current = pairs.find(r => r.capital === capital && r.hold === hold && r.pooled === pooled);
  const equal = arms.find(r => r.method === 'EQUAL');
  const labels = arms[0]?.curve.map(d => d.day) ?? [];
  const cursor = Math.min(selectedDay, labels.length - 1);
  const colors = ['#65c4e6', '#d4a362', '#ab98e0', '#66b795', '#df8893'];
  return <details open><summary>同一批选股 · 连续账户配置对照</summary>
    <div className="al-signal-controls">
      <label>本金 <select value={capital} onChange={e => setCapital(Number(e.target.value))}>
        {terms.capitals.map(x => <option key={x} value={x}>{x.toLocaleString()} 元</option>)}</select></label>
      <label>每日入选 <select value={count} onChange={e => setCount(Number(e.target.value))}>
        {terms.counts.map(x => <option key={x} value={x}>{x} 只</option>)}</select></label>
      <label>持有 <select value={hold} onChange={e => setHold(Number(e.target.value))}>
        {terms.hold_days.map(x => <option key={x} value={x}>{x} 个交易日</option>)}</select></label>
      <label>整手分配 <select value={Number(pooled)} onChange={e => setPooled(e.target.value === '1')}>
        <option value="0">单股向下取整</option><option value="1">统一分配剩余预算</option></select></label>
    </div>
    <TerminalSeries title="连续账户累计扣费收益" labels={labels} baseline={0} selected={cursor} onPick={setDay}
      format={percent} lines={arms.map((r, i) => ({ name: portfolioMethods[r.method], color: colors[i],
        values: r.curve.map(d => d.equity / capital - 1) }))} />
    <p>{labels[cursor]} 入选股票及原始评分　{(study.rankings[labels[cursor]] ?? []).slice(0, count)
      .map(([code, score]) => code + ' ' + score.toPrecision(3)).join('　') || '无当日信号'}</p>
    <table><thead><tr>{['配置方法', '扣费收益', '较等权／百分点', '最大回撤', '日均仓位', '双边成交额／本金', '费用／元', '成交', '期末持股'].map(h => <th key={h}>{h}</th>)}</tr></thead>
      <tbody>{arms.map(r => <tr key={r.method}><th>{portfolioMethods[r.method]}</th><td className={tint(r.net)}>{percent(r.net)}</td>
        <td className={tint(equal ? r.net - equal.net : 0)}>{equal ? points(r.net - equal.net) : '—'}</td>
        <td>{percent(-r.drawdown)}</td><td>{availablePercent(r.meanExposure)}</td><td>{r.turnover.toFixed(2)} 倍</td>
        <td>{cash(r.fees)}</td><td>{r.fills} 笔</td><td>{r.positions} 只</td></tr>)}</tbody></table>
    {current && <details open><summary>评分权重比等权多赚在哪里？</summary>
      <table><thead><tr>{['本金／元', '持有期', '整手分配', '持仓及成交价差／元', '节省税费／元', '扣费差额／元', '收益差／百分点'].map(h => <th key={h}>{h}</th>)}</tr></thead>
        <tbody>{pairs.map(r => <tr key={[r.capital, r.hold, r.pooled].join('-')} aria-selected={r === current}>
          <th>{cash(r.capital)}</th><td>{r.hold} 日</td><td>{r.pooled ? '剩余预算再分配' : '单股取整'}</td>
          <td>{cash(r.gross)}</td><td>{cash(r.feeSaving)}</td><td>{cash(r.netYuan)}</td><td className={tint(r.net)}>{points(r.net)}</td></tr>)}</tbody></table>
      <p>所选条件下各股的税费前差额（元，含期末估值）　{current.stocks.map(([code, pnl]) =>
        code + ' ' + (pnl > 0 ? '+' : '') + cash(pnl)).join('　') || '各股均为零'}
        {current.rounding !== 0 && '　分位舍入差 ' + cash(current.rounding)}</p>
    </details>}
    <details><summary>期末现金、盈亏与未成交原因</summary><table><thead><tr>{['配置', '可用现金／元', '已实现含应收红利／元',
      '持仓浮盈亏／元', '沿用估值的持仓日数', '受限情况／次数'].map(h => <th key={h}>{h}</th>)}</tr></thead>
      <tbody>{arms.map(r => <tr key={r.method}><th>{portfolioMethods[r.method]}</th><td>{cash(r.cash)}</td><td>{cash(r.realized)}</td>
        <td>{cash(r.unrealized)}</td><td>{r.curve.reduce((sum, d) => sum + d.stale, 0)}</td>
        <td>{Object.entries(r.blocked).map(([why, n]) => why + ' ×' + n).join('，') || '无'}</td></tr>)}</tbody></table></details>
    <p>历史回放 · {Object.keys(study.rankings).length} 个信号日。{terms.signal_clock} 冻结选股，十分钟后结束的五分钟线按开盘价撮合；
      到期按 {terms.exit_clock} 结束的五分钟线退出。每日新批次预算取权益的 {(terms.exposure * 100).toFixed(0)}% 除以持有天数，并受可用现金限制。
      风险配置使用决策前最近 12 个五分钟收益，风险平价与最小方差使用同期收缩协方差。未卖出股份跨日保留，期末按账面价格估值。</p>
  </details>;
}

function RevisionReturns({ arms }: { arms: Record<string, RevisionArm> }) {
  return <table><thead><tr>{['评分行情', '期末权益／元', '区间扣费收益', '费用／元', '成交笔数'].map(h => <th key={h}>{h}</th>)}</tr></thead>
    <tbody>{Object.entries(arms).map(([name, r]) => <tr key={name}><th>{name}</th><td>{cash(r.equity)}</td>
      <td className={tint(r.net)}>{percent(r.net)}</td><td>{cash(r.fees)}</td><td>{r.fills}</td></tr>)}</tbody></table>;
}

function QuoteRevisionComparison({ study }: { study: RevisionStudy }) {
  const replay = study.accountReplay;
  return <details open><summary>行情修订改变了哪些买入决定？</summary>
    <p>{study.start.slice(0, 10)} · {study.points} 个决策时点 · 截至 {study.knownAt.slice(11, 19)}。
      原始评分有 {study.recordedMatches} 个时点与账户账本完全一致。</p>
    <table><thead><tr>{['变动评分／可比评分', `前${study.slots}顺序变化`, `前${study.slots}成员变化`].map(h => <th key={h}>{h}</th>)}</tr></thead>
      <tbody><tr><td>{study.changedScores}／{study.scorePairs}</td><td>{study.changedRanks} 个时点</td>
        <td>{study.changedMembers} 个时点</td></tr></tbody></table>
    {replay && <><p><strong>继承账户持仓</strong> · {replay.status}{replay.points != null && `（${replay.matched}/${replay.points}）`}</p>
      {replay.arms && <><p>期初权益 ¥{cash(replay.initialEquity!)}，可用现金 ¥{cash(replay.initialCash!)}，持有 {replay.initialHoldings} 只股票。
        买入指令变化 {replay.changedBuys} 个时点，成交变化 {replay.changedFills} 个时点。</p><RevisionReturns arms={replay.arms} /></>}</>}
    <details open={!replay?.arms}><summary>现金起步对照 · ¥{cash(study.capital)}</summary>
      <p>买入指令变化 {study.changedBuys} 个时点，成交变化 {study.changedFills} 个时点。</p><RevisionReturns arms={study.arms} /></details>
    <p>两组使用同一决策时钟、当时成交价和估值行情。修订组仅替换原评分窗口中同一时刻的报价。</p>
  </details>;
}

function RidgeEvidence({ evidence }: { evidence: NonNullable<ExistingStudy['rankEvidence']> }) {
  return <details><summary>留出段因子与模型排名</summary>
    <p>{Object.entries(evidence.coverage).map(([name, row]) => `${name} ${row.rows} 条可买且可估值，${row.blocked} 条无法退出，${row.partial} 条部分退出`).join('。')}。</p>
    <table><thead><tr>{['因子或模型', '样本', '有效日', 'Rank IC', '高低分组收益差', '前三顺序一致日'].map(label => <th key={label}>{label}</th>)}</tr></thead>
      <tbody>{Object.entries(evidence.rows).flatMap(([name, rows]) => Object.entries(rows).map(([label, row]) => {
        const match = label === '可买且可估值' ? evidence.rankingMatches[name] : undefined;
        return <tr key={`${name}-${label}`}><th>{name}</th><td>{label}</td><td>{row.days}</td><td>{row.rankIC?.toFixed(3) ?? '—'}</td>
          <td>{row.topSpread == null ? '—' : percent(row.topSpread)}</td><td>{match ? `${match.topThree}/${match.days}` : '—'}</td></tr>;
      }))}</tbody></table>
    {evidence.selected && <table><thead><tr>{['尾盘候选前三', '可核验／入选', '平均毛收益', '平均扣费收益', '扣费胜率', '较同日候选均值'].map(
      label => <th key={label}>{label}</th>)}</tr></thead><tbody>{Object.entries(evidence.selected).map(([label, row]) =>
      <tr key={label}><th>{label}</th><td>{row.measured}/{row.chosen}</td><td>{availablePercent(row.gross)}</td>
        <td>{availablePercent(row.net)}</td><td>{availablePercent(row.positive)}</td><td>{availablePercent(row.poolExcess)}</td></tr>)}</tbody></table>}
  </details>;
}

function RoeVariants({ study }: { study: NonNullable<ExistingStudy['roeVariants']> }) {
  return <details><summary>价值陷阱与 ROE 四组对照</summary>
    <p>行业和市值配平后，各次调仓可比目标 {study.coverage.map(row => `${row.matched}/${row.original}`).join('、')} 只，其余预算保留现金。</p>
    {Object.entries(study.results).map(([label, rows]) => <section key={label}><h4>{label}</h4>
      <ReplayComparison rows={Object.entries(rows)} />
      {Object.values(rows).some(row => row.holdingsAudit?.days) && <table><thead><tr>{['实际持仓', '共同收盘日', '平均股仓', '纯价值平均股仓',
        '与目标权重偏差', '与纯价值权重偏差'].map(name => <th key={name}>{name}</th>)}</tr></thead>
        <tbody>{Object.entries(rows).map(([name, row]) => row.holdingsAudit?.days ? <tr key={name}><th>{name}</th><td>{row.holdingsAudit.days}</td>
          <td>{percent(row.holdingsAudit.stockExposure)}</td><td>{percent(row.holdingsAudit.controlExposure)}</td>
          <td>{percent(row.holdingsAudit.targetDrift)}</td><td>{percent(row.holdingsAudit.peerDrift)}</td></tr> : null)}</tbody></table>}
    </section>)}
  </details>;
}

function ReversalExits({ phases }: { phases: NonNullable<ExistingStudy['morningExits']> }) {
  return <details><summary>A06 买入日早盘修复与次日退出</summary>
    <table><thead><tr>{['样本', '规则', '扣费收益', '最大回撤', '费用／元', '成交'].map(label => <th key={label}>{label}</th>)}</tr></thead>
      <tbody>{Object.entries(phases).flatMap(([phase, data]) => Object.entries(data.results).map(([label, row]) =>
        <tr key={`${phase}-${label}`}><td>{phase} · {data.start} 至 {data.end}</td><th>{label}</th><td>{percent(row.net)}</td>
          <td>{percent(row.dd)}</td><td>{cash(row.fees)}</td><td>{row.fills}</td></tr>))}</tbody>
    </table></details>;
}

function QualityAttribution({ detail }: { detail: NonNullable<ExistingStudy['qualityAttribution']> }) {
  const groups = { '行业（差异前六）': detail.industries, 市值: detail.sizes, '上年同期盈利持续性': detail.roeHistory };
  return <details><summary>ROE 相对纯价值的收益归因</summary>
    <p>{detail.decisions} 次历史调仓。ROE 与纯价值分别有 {detail.unverifiedActions.join('／')} 个持仓证券日的权益待核验，
      {' '}两组未分摊贡献差 {points(detail.unallocated)} 个百分点。{detail.leverage}。</p>
    <table><thead><tr>{['分组', '类别', 'ROE 贡献', '纯价值贡献', '差值／百分点'].map(label => <th key={label}>{label}</th>)}</tr></thead>
      <tbody>{Object.entries(groups).flatMap(([type, rows]) => rows.map(row => <tr key={`${type}-${row.key}`}>
        <td>{type}</td><th>{row.key}</th><td>{percent(row.roe)}</td><td>{percent(row.value)}</td><td>{points(row.difference)}</td>
      </tr>))}</tbody>
    </table></details>;
}

const notes: Record<string, string> = {
  quality:
    '利润同比超过 10%，营收同比、ROE 为正，PE TTM 在 0 至 30 倍之间。按利润增速（上限 100%）除以市盈率排序。持满 20 个交易日或亏损达 8% 次日开盘退出，期内不因名次波动换股。只使用前一交易日收盘已披露的财报与估值。',
  catch:
    '前一日行业 5 日涨幅位于前 20%，跑赢沪深 300，上涨股票至少六成且行业放量。从强行业中选涨幅落后、昨日放量上涨的股票。持有满 3 日后行业转弱、持满 10 日或收盘亏损达 6% 时，次日开盘卖出。',
  lead: '与补涨方案使用同一行业筛选和退出条件，行业内优先选 5 日涨幅最高的股票。',
  peer: '在同一强行业按证券代码的固定散列顺序抽样，采用与补涨方案相同的退出规则。',
  hold: '期初从历史可选股票池按代码固定散列抽样，每行业最多一只，等额预算建仓后持有。整手取整，保留余款。单次抽样不能代表全市场。',
};
const pead =
  '首次披露净利润同比增长、ROE 为正。下个交易日跳空强于行业和指数，前三根 5 分钟线完整且第 15 分钟高于开盘，按下一根开盘撮合。持有期满或收盘亏损达 6% 时次日退出。利润增长只是代理指标，缺少分析师预期。';

export function AlphaResearch({onAccounts, onPaperAccount, onExperiment}: {
  onAccounts: (id?: string) => void;
  onPaperAccount?: (id: number) => void;
  onExperiment?: (id: number) => void;
}) {
  const params = new URLSearchParams(window.location.search);
  const studyId = params.get('alphaStudy') ?? '';
  const [view, setView] = useState(() => {
    const query = new URLSearchParams(window.location.search);
    return query.has('alphaMechanisms') || ['A03','A05','A06','A07'].includes(studyId) ? 'mechanisms' : 'daily';
  });
  const [updated, useUpdated] = useState(true);
  const [day, date] = useState(params.get('proposalDay') ?? '');
  const [sample, change] = useState('检验');
  const [cap, capital] = useState(10000);
  const [selected, pick] = useState(studyId==='A04' ? 'quality' : 'ai');
  const [cursor, setCursor] = useState(-1);
  const [data, set] = useState<Report>();
  const [error, fail] = useState('');
  const [tick, refresh] = useState(0);
  const [studyHash, setStudyHash] = useState(() => window.location.hash);
  useEffect(() => {
    const syncStudy = () => setStudyHash(window.location.hash);
    window.addEventListener('hashchange', syncStudy);
    return () => window.removeEventListener('hashchange', syncStudy);
  }, []);
  useEffect(() => {
    const ctrl = new AbortController();
    fail('');
    const linkedJob = /^#cross-research-(\d+)$/.exec(studyHash);
    api<Report>('/api/quant/paper/versions/desk-studies', {
      method: 'POST',
      body: JSON.stringify({ mode: 'alphaResearch', version: 1, date: day || undefined, researchJob: linkedJob ? Number(linkedJob[1]) : undefined }),
      signal: ctrl.signal,
    })
      .then((v) => {
        if (!ctrl.signal.aborted) {
          set(v);
        }
      })
      .catch((e) => {
        if (!ctrl.signal.aborted) {
          fail(String(e));
        }
      });
    return () => ctrl.abort();
  }, [day, tick, studyHash]);
  const { daily } = data ?? {};
  const baseline = (updated ? data?.revised : null) ?? data?.baseline;
  const forward = sample === '前向模拟';
  const rows = [
    ...(daily?.results[sample] ?? []).filter((r) => r.key === 'ai' || forward),
    ...(baseline?.results[sample] ?? []),
    ...(data?.quality?.results[sample] ?? []).filter((r) => r.key === 'quality'),
  ].filter((r) => r.capital === (forward ? 10000 : cap));
  const row = rows.find((r) => r.key === selected) ?? rows[0];
  const ai = row?.key === 'ai';
  const study = row?.key === 'quality' ? data?.quality : ai || forward ? daily : baseline;
  const control = study?.results[sample]?.find((r) => r.key === 'hold' && r.capital === row?.capital);
  const gates = study?.gates[row?.key];
  const days = row?.curve.map((p) => p.day) ?? [];
  const cover = days.map((d) => baseline?.coverage[d]).filter((a): a is number[] => !!a);
  const sum = (i: number) => cover.reduce((n, a) => n + a[i], 0);
  const plan = daily?.plan;
  const opening = (plan?.settlement ?? plan?.accounts)?.[selected === 'hold' ? 'hold' : 'ai'];
  const reset = () => setCursor(-1);
  return (
    <section className="desk-study alpha-lab">
      <header className="ds-controls">
        <strong>每日 AI 策略</strong>
        <span>交易日晚间自主研究 · 冻结原策略按各自规则运行</span>
        {view === 'daily' && (
          <>
            <select
              aria-label="提案日期"
              value={day}
              onChange={(e) => {
                date(e.target.value);
                pick('ai');
                change('检验');
                reset();
              }}
            >
              <option value="">最新提案</option>
              {data?.dates.map((d) => (
                <option key={d} value={d}>
                  {d}
                  {data.active?.includes(d) ? ' · 模拟中' : ''}
                </option>
              ))}
            </select>
            <span>
              {data?.status.date} {data?.status.state ?? '等待本机任务'}
            </span>
          </>
        )}
        <button onClick={() => refresh(tick + 1)}>刷新</button>
      </header>
      <nav>
        <button aria-pressed={view === 'daily'} onClick={() => setView('daily')}>
          策略筛选与回测
        </button>
        <button aria-pressed={view === 'mechanisms'} onClick={() => setView('mechanisms')}>
          策略机制对照
        </button>
        <button onClick={() => onAccounts()}>
          查看模拟执行 ↗
        </button>
      </nav>
      {view === 'mechanisms' && !data && !error && <p role="status">正在读取策略机制对照与账户反馈…</p>}
      {view === 'mechanisms' && data && <AlphaMechanisms initialGroup={studyId} onAccount={onAccounts} study={data.mechanisms} feedback={data.feedback} />}
      {error && <p role="alert">{error}</p>}
      {view === 'daily' && (
        <>
          <ManagedComparisons campaigns={data?.crossResearch ?? []} onAccount={onPaperAccount} />
          {!!data?.existingStudies?.length && <article className="rw-panel" aria-label="既有策略复验">
            <header><strong>既有策略复验</strong><span>历史回放与前向模拟</span></header>
            {data.existingStudies.map(study => <details key={study.key}>
              <summary>{study.title}{study.revisions ? ` · 最近决策 ${study.revisions.start.slice(0, 10)}`
                : study.horizons ? ` · 检验段 ${study.horizons.start} 至 ${study.horizons.end}`
                : study.start && ` · ${study.start} 至 ${study.end}`}</summary>
              {study.key === '1' && data.momentumForward && <p>
                <button onClick={() => onPaperAccount?.(data.momentumForward!.id)}>独立模拟 #{data.momentumForward.id}</button>
                {' · '}{data.momentumForward.commonCloses && data.momentumForward.net != null && data.momentumForward.control != null
                  ? `${data.momentumForward.day} · ${data.momentumForward.commonCloses} 个共同收盘 · 最短持有 ${percent(data.momentumForward.net)}／原规则 ${percent(data.momentumForward.control)}`
                  : '等待首个共同收盘'}
              </p>}
              {study.key === '1' && data.capitalForward && <CapitalForward result={data.capitalForward} open={onPaperAccount} />}
              {study.key === '1' && data.minuteAudit && <MinuteAudit result={data.minuteAudit} />}
              {study.revisions && <QuoteRevisionComparison study={study.revisions} />}
              {study.observed && <MomentumObserved result={study.observed} />}
              {study.observed && <p>完整归档行情回放 · {study.start} 至 {study.end}</p>}
              {study.matchedSample && <p>同一训练样本 {study.matchedSample.rows} 条。固定入场数量的标签中，
                {' '}{study.matchedSample.partialExitRows} 条有剩余股份按退出窗口收盘价估值。</p>}
              {study.key === '3' && data.ridgeForward && <RidgeForward result={data.ridgeForward} open={onPaperAccount} />}
              {study.horizons?.portfolios && <PortfolioComparison study={study.horizons.portfolios} />}
              {study.horizons && <HorizonComparison study={study.horizons} />}
              {study.rankEvidence && <RidgeEvidence evidence={study.rankEvidence} />}
              {study.key === '3' && data.minuteAudit?.ridge && <p>{data.minuteAudit.day} 实际买入 {data.minuteAudit.ridge.fills} 笔，
                {' '}成交额 ¥{cash(data.minuteAudit.ridge.gross)}，入场费用 ¥{cash(data.minuteAudit.ridge.entryFees)}。
                {' '}按成交价平价退出，仅佣金及税费往返占 {percent(data.minuteAudit.ridge.flatPriceCost)}。</p>}
              {study.arms.length ? <table>
                <thead><tr>{['版本', '扣费收益', '策略对照', study.benchmarkLabel ?? '基准', '费用／元', '成交'].map(label =>
                  <th key={label}>{label}</th>)}</tr></thead>
                <tbody>{study.arms.map(row => <tr key={row.label}><th>{row.label}</th>
                  <td>{row.net == null ? '—' : percent(row.net)}</td>
                  <td>{row.control == null ? '—' : percent(row.control)}</td>
                  <td>{row.benchmark == null ? '—' : percent(row.benchmark)}</td>
                  <td>{cash(row.fees)}</td><td>{row.fills}</td></tr>)}</tbody>
              </table> : study.key === 'A06' && <p>成交 {study.fills} 笔，扣费 {percent(study.net ?? 0)}，前三只贡献股合计
                {' '}{cash(study.topContribution ?? 0)} 元，成交及期末估值与原净值对账差 {cash(study.reconciliation ?? 0)} 元。</p>}
              {study.morningExits && <ReversalExits phases={study.morningExits} />}
              {study.qualityAttribution && <QualityAttribution detail={study.qualityAttribution} />}
              {study.roeVariants && <RoeVariants study={study.roeVariants} />}
            </details>)}
          </article>}
          <CrossSectionResearch campaigns={data?.crossResearch ?? []} onAccount={onPaperAccount} />
          <article className="rw-panel" aria-label="Astra 完整策略研究">
            <header><strong>Astra 完整策略研究</strong><span>虚拟本金 · 历史留出段</span></header>
            {!data?.pythonResearch?.length && <p>等待首个完整 Python 研究任务。</p>}
            {data?.pythonResearch?.map((research, index) => <details key={research.id} open={index === 0 || undefined}>
              <summary>{research.day} · {research.direction?.hypothesis ?? '正在形成研究假设'}</summary>
              <p>{research.message}</p>
              {research.direction && <p>{research.direction.mechanism} · 证伪条件 {research.direction.falsifier} · 对照 {research.direction.comparison}
                {!!research.direction.baseVersion && <> · 从 #{research.direction.baseVersion} 独立迭代</>}</p>}
              {research.source?.url && <a href={research.source.url} target="_blank" rel="noreferrer">{research.source.title}</a>}
              {research.funding && <p>研究本金 {cash(research.funding.amount)} 元 · {research.funding.reason}</p>}
              {research.dynamicUniverse && <a href={'#cross-research-' + research.id}>查看逐日股票池和回测对照</a>}
              {research.enrollment && <p>{research.enrollment}。</p>}
              {!!research.forward?.length && <div aria-label="共同收盘的前向结果">
                {research.forward.map(row => <p key={row.id}>前向 #{row.id} · 截至 {row.day} · {row.days} 个共同收盘日 ·
                  扣费收益 {percent(row.net)} · {row.excess == null ? '沪深 300 缺共同收盘' : '相对沪深 300 ' + points(row.excess) + ' 个百分点'}</p>)}
              </div>}
              {!!research.pair.length && <table>
                <thead><tr>{['本金 / 元','扣费收益','相对沪深 300','最大回撤','费用 / 元','成交','收盘日','实验与账户'].map(label => <th key={label}>{label}</th>)}</tr></thead>
                <tbody>{research.pair.map(row => {
                  const version = research.versions.find(item => item.capital === row.capital);
                  return <tr key={row.capital}>
                    <th>{cash(row.capital)}</th><td>{row.net == null ? '缺收盘' : percent(row.net)}
                      {row.improvement != null && <small> 较原版 {points(row.improvement)} 个百分点</small>}</td>
                    <td>{row.excess == null ? '缺共同收盘' : points(row.excess) + ' 个百分点'}</td>
                    <td>{percent(row.drawdown)}</td><td>{cash(row.fees)}</td><td>{row.fills}</td><td>{row.closes}</td>
                    <td>{version && <button onClick={() => onExperiment?.(version.id)}>查回测</button>}
                      {version?.started && <button onClick={() => onPaperAccount?.(version.id)}>查模拟账户</button>}</td>
                  </tr>;
                })}</tbody>
              </table>}
            </details>)}
          </article>
          <nav>
            {['开发', '检验', '前向模拟'].map((s) => (
              <button
                key={s}
                aria-pressed={sample === s}
                onClick={() => {
                  change(s);
                  reset();
                }}
              >
                {s === '前向模拟' ? s : s + '期回测'}
              </button>
            ))}
            <span />
            {(forward ? [10000] : [10000, 100000]).map((c) => (
              <button
                key={c}
                aria-pressed={forward || cap === c}
                onClick={() => {
                  capital(c);
                  reset();
                }}
              >
                {c / 10000} 万元
              </button>
            ))}
          </nav>
          {!forward && data?.revised && (
            <article>
              <header>
                <strong>A02 财报开盘数据</strong>
                <button onClick={() => useUpdated(!updated)}>
                  {updated ? '补数版 · 切换到原始版' : '原始版 · 切换到补数版'}
                </button>
              </header>
              <p>
                完整研究区间共 {Object.values(data.baseline?.coverage ?? {}).reduce((n, v) => n + v[1], 0)}{' '}
                个跳空事件，原始版核对{' '}
                {Object.values(data.baseline?.coverage ?? {}).reduce((n, v) => n + v[2], 0)}{' '}
                个开盘窗口。补数版核对 {Object.values(data.revised.coverage).reduce((n, v) => n + v[2], 0)}{' '}
                个。按相同规则重跑，切换可比较收益。
              </p>
            </article>
          )}
          {forward && daily?.enabled && (
            <article>
              <header>
                <strong>{selected === 'hold' ? '被动持有' : daily.spec.title} · 开盘模拟</strong>
                <span>
                  开通 {daily.enabled} · 漏跑 {daily.missed?.length ?? 0} 天
                </span>
              </header>
              {!!daily.missed?.length && <p>未补单日期 {daily.missed.join('、')}</p>}
              {plan && opening ? (
                <>
                  <p>
                    {plan.day} · 定单 {plan.stamp.slice(0, 16).replace('T', ' ')} ·{' '}
                    {plan.matched ? '已撮合 ' + plan.matched.slice(11, 19) : '未撮合'} · 现金 ¥{' '}
                    {cash(opening.book.cash)}
                  </p>
                  {opening.orders.map((o) => (
                    <p key={o.code}>
                      {o.side === 'BUY' ? '买入' : '卖出'} {o.name} · {o.sector} · {o.note} ·{' '}
                      {o.quantity ? o.quantity + ' 股 × ' + o.price : (o.reason ?? '等待开盘')}
                    </p>
                  ))}
                  {!opening.orders.length && <p>无需调整仓位</p>}
                  <footer>
                    当前持仓{' '}
                    {Object.entries(opening.book.positions)
                      .map(([code, p]) => code + ' ' + p.lots.reduce((n, l) => n + l[1], 0) + ' 股')
                      .join(' / ') || '空仓'}
                  </footer>
                </>
              ) : (
                <p>等待生成盘前计划</p>
              )}
            </article>
          )}
          {!row ? (
            <p>
              {!data
                ? '读取研究记录…'
                : forward
                  ? daily?.enabled
                    ? '已入选，等待下一交易日收盘。'
                    : '所选提案尚未进入模拟，检验期列出了原因。'
                  : '尚无回测，请查看上方任务状态。'}
            </p>
          ) : (
            <>
              <article>
                <header>
                  <strong>{row.label}</strong>
                  <span>
                    {days[0]} — {days[days.length - 1]} · {days.length} 个交易日 ·{' '}
                    {forward ? '前向模拟 · 收盘估值' : '历史回测'} · 沪深 300
                  </span>
                </header>
                <div className="al-kpi">
                  {[
                    ['扣费收益', percent(row.net), tint(row.net)],
                    ['沪深 300', percent(row.net - row.excess)],
                    ['超额 / 百分点', points(row.excess), tint(row.excess)],
                    ['最大回撤', percent(-row.dd)],
                    ['佣金与税 / 元', cash(row.fees)],
                    ['成交 / 持仓', row.fills + ' 笔 / ' + row.open + ' 只'],
                  ].map(([k, v, c]) => (
                    <div key={k}>
                      {k}
                      <b className={c}>{v}</b>
                    </div>
                  ))}
                </div>
              </article>
              <div className="al-grid">
                <article>
                  <TerminalSeries
                    title="累计收益"
                    labels={days}
                    selected={cursor < 0 ? days.length - 1 : cursor}
                    onPick={setCursor}
                    format={percent}
                    baseline={0}
                    height={222}
                    lines={[
                      { name: '所选策略', color: '#52adff', values: row.curve.map((p) => p.net) },
                      {
                        name: '沪深 300',
                        color: '#99acbf',
                        dashed: true,
                        values: row.curve.map((p) => p.index),
                      },
                      ...(control && row.key !== 'hold'
                        ? [
                            {
                              name: '同期被动持有',
                              color: '#ba91f9',
                              values: control.curve.map((p) => p.net),
                            },
                          ]
                        : []),
                    ]}
                  />
                  <TerminalSeries
                    title="股票仓位"
                    labels={days}
                    selected={cursor < 0 ? days.length - 1 : cursor}
                    onPick={setCursor}
                    format={(v) => (100 * v).toFixed(1) + '%'}
                    baseline={0}
                    columns
                    height={96}
                    lines={[{ name: '日终仓位', color: '#55bed2', values: row.curve.map((p) => p.weight) }]}
                  />
                </article>
                <article>
                  <header>
                    <strong>策略与对照</strong>
                    <span>超额为百分点 · 点击切换</span>
                  </header>
                  <div className="al-scroll">
                    <table>
                      <thead>
                        <tr>
                          <th>策略 / 区间</th>
                          <th>扣费</th>
                          <th>超额</th>
                          <th>回撤</th>
                        </tr>
                      </thead>
                      <tbody>
                        {rows.map((r) => (
                          <tr
                            key={r.key}
                            data-chosen={r === row}
                            onClick={() => {
                              pick(r.key);
                              reset();
                            }}
                          >
                            <td>
                              <button aria-pressed={r === row}>{r.label}</button>
                              {r.curve[0].day !== days[0] ||
                              r.curve[r.curve.length - 1]?.day !== days[days.length - 1] ? (
                                <small>
                                  {r.curve[0].day} — {r.curve[r.curve.length - 1]?.day}
                                </small>
                              ) : null}
                            </td>
                            <td className={tint(r.net)}>{percent(r.net)}</td>
                            <td className={tint(r.excess)}>{points(r.excess)}</td>
                            <td>{percent(-r.dd)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  <footer>
                    <b>{gates ? (gates.length ? '暂缓模拟' : '通过检验') : '研究对照 · 不单独启动模拟'}</b>
                    {gates?.map((s) => (
                      <small key={s}>{s}</small>
                    ))}
                  </footer>
                </article>
              </div>
              <article>
                <header>
                  <strong>{ai ? 'Codex 提案 · ' + daily?.date : '策略规则'}</strong>
                  <span>{row.stale} 个持仓日沿用旧估值</span>
                </header>
                <p>{ai ? daily?.spec.rationale : (notes[row.key] ?? pead)}</p>
                {ai && daily?.spec.source && (
                  <p>
                    {daily.spec.source} · 可检验预测　{daily.spec.prediction}
                    <br />
                    失效条件　{daily.spec.falsifier}
                    <br />
                    对照　{daily.spec.comparison}
                  </p>
                )}
                {ai && <code>{daily?.spec.formula}</code>}
                {!ai && !notes[row.key] && (
                  <footer>
                    本区间 {sum(1)} 个跳空事件 → {sum(2)} 个开盘窗口可核对 → {sum(3)}{' '}
                    个确认。缺失样本可能改变结论。
                  </footer>
                )}
                <details>
                  <summary>选股范围、交易成本与入选规则</summary>
                  <p>
                    沪深历史行业成分，连续 21 日行情，前 20 日平均成交额至少 2,000 万元，行业至少 5 只。最多 3
                    只，各行业 1 只，每只预算 1/3。T+1、整手、单边佣金 0.03% 最低 5 元，卖出印花税
                    0.05%，计入滑点。
                    {ai && daily?.executionMethod === 'RAW_FIRST_5M'
                      ? '本提案按首根五分钟实际未复权行情撮合。'
                      : '存档日线用复权开盘近似成交，存档财报策略的分钟量按金额估算。'}
                    期末持仓按收盘估值，未强制卖出。指数自区间前收起算。
                  </p>
                  <p>
                    两档检验均需盈利、跑赢指数和被动对照、回撤不超 10%、估值完整、至少 3 个入场日和 5
                    次完整交易。补涨另需跑赢领涨和行业抽样。重复使用的历史区间只用于筛选。每日新提案通过后，从后续交易日开始独立记账，最多两套，各
                    1 万元。盘前冻结委托，09:35 至 09:40 前按首根 5
                    分钟线开盘价加滑点撮合，日终估值。模拟另设账户回撤达 10%
                    后停止买入并尝试退出。休眠漏跑不补单。各账户独立记账，已开户的提案可在「模拟执行 → 账户运行」查看。
                  </p>
                </details>
              </article>
              <article>
                <header>
                  <strong>买卖与风控</strong>
                  <span>{row.orders.length} 条委托 · 按交易时间倒序</span>
                </header>
                <div className="al-scroll">
                  <table>
                    <thead>
                      <tr>
                        {['时间', '证券', '行业', '操作', '股数', '价格', '税费 / 元', '决策原因'].map(
                          (h) => (
                            <th key={h}>{h}</th>
                          ),
                        )}
                      </tr>
                    </thead>
                    <tbody>
                      {row.orders
                        .slice()
                        .reverse()
                        .map((e, i) => (
                          <tr key={i}>
                            <td>{e.available.replace('T', ' ')}</td>
                            <td>
                              {e.name} {e.code}
                            </td>
                            <td>{e.sector}</td>
                            <td>{e.side === 'BUY' ? '买入' : '卖出'}</td>
                            <td>{e.quantity ?? '未成交'}</td>
                            <td>{e.price ?? '—'}</td>
                            <td>{e.fee ?? '—'}</td>
                            <td>{e.reason ?? e.note}</td>
                          </tr>
                        ))}
                    </tbody>
                  </table>
                </div>
                {!row.orders.length && <p>该区间无委托</p>}
              </article>
            </>
          )}
        </>
      )}
      <div className="al-grid">
        {data?.accounts.map((a) => (
            <article key={a.id}>
              <header>
                <strong>盘中账户 #{a.id}</strong>
                <span>{a.at.slice(0, 16).replace('T', ' ')}</span>
              </header>
              <p>
                累计 {percent(a.net)} · 原股票池等权 {percent(a.pool)} · {a.fills} 笔成交 · 费用 ¥{' '}
                {cash(a.fees)}
                ，占本金 {((100 * a.fees) / a.capital).toFixed(2)}%。保持原成交不变，简单加回费用后{' '}
                {percent(a.net + a.fees / a.capital)}。
              </p>
              <details>
                <summary>
                  池内涨幅与成交覆盖 · {a.stocks.filter((s) => s.min > a.capital).length} 只期初一手超本金
                </summary>
                <table>
                  <tbody>
                    {a.stocks.map((s) => (
                      <tr key={s.code}>
                        <td>{s.code}</td>
                        <td>{percent(s.net)}</td>
                        <td>期初一手约 ¥ {cash(s.min)}</td>
                        <td>
                          {s.held ? '曾成交' : '未成交'}
                          {s.rejected?.map((r) => (
                            <small key={r} style={{ whiteSpace: 'normal' }}>
                              {r}
                            </small>
                          ))}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </details>
            </article>
          ))}
      </div>
    </section>
  );
}
