import { useState } from 'react';
import { DistributionPerformance, DistributionRanking } from './OvernightDistribution';
import { RegimePerformance, RegimeRanking } from './OvernightRegime';
import { LossPerformance, LossRanking } from './OvernightLossGuard';
import { ShadowAccounts } from './OvernightShadowAccounts';
import { ContinuationPerformance, ContinuationRanking } from './OvernightContinuation';
import { EnvironmentPerformance, EnvironmentRanking } from './OvernightEnvironment';
import { ScanPerformance, ScanRanking } from './OvernightScanPath';
import { OvernightStagedRanking } from './OvernightStagedRanking';
import type { ExitHorizon, OvernightAutomationJob, OvernightMode, OvernightQuantEvaluation } from './overnightTypes';
import { horizonLabels, percent } from './OvernightHorizons';
import { directionBand } from './overnightDirectionPresentation';
import type { ShadowSummary } from './overnightShadowTypes';

const probability = (n?: number | null) => n == null ? '样本不足' : `${(100 * n).toFixed(1)}%`;
const family = { DAILY_MINUTE: '日线＋分钟', JOINT: '联合模型', LOCAL: '个股模型' };
type Method = 'original' | 'staged' | 'continuation' | 'scan' | 'environment' | 'distribution' | 'loss' | 'regime';
const methods = {
  envBase: '环境同期原榜', envIndustry: '行业修正', envPool: '行业与来源',
  scanBase: '扫描同期原榜', scanControl: '去掉变化特征', scanPath: '扫描修正',
  continuation: '量价延续', continuationBase: '量价同期原榜',
  base: '原榜', selected: '净收益排序', risk: '涨跌风险对照', riskBase: '风险组同期原榜',
  staged: '分段收益', stagedBase: '分段同期原榜', gap: '仅按开盘', gapBase: '开盘组同期原榜',
};

export function ShadowRanking({ job, onSelect }: { job: OvernightAutomationJob; onSelect: (code: string) => void }) {
  const [target, setTarget] = useState<ExitHorizon>('10:00');
  const [risk, setRisk] = useState(false);
  const [method, setMethod] = useState<Method>('original');
  const study = job.shadowStudy;
  const result = study?.targets[target];
  if (!study || !result) {
    return <p>该窗口没有冻结 V2 估计。</p>;
  }
  const staged = method === 'staged' && !!study.staged;
  const continuation = method === 'continuation' && !!study.continuation;
  const env = method === 'environment' && !!study.environment;
  const dist = method === 'distribution' && !!study.distribution;
  const regime = method === 'regime' && !!study.regime;
  const loss = method === 'loss' && !!study.lossGuard;
  const scan = method === 'scan' && !!study.scanPath;
  const rows = result.rows ?? [];
  const available = rows[0]?.riskScore != null;
  const selected = available && risk ? [...rows].sort((a, b) => (b.riskScore ?? 0) - (a.riskScore ?? 0) || a.code.localeCompare(b.code)) : rows;
  const direction = new Map(study.direction?.rows?.map(r => [r.code, r]));
  return <section className="overnight-factor-panel" aria-label="V2 排序研究">
    <header><b>{regime ? '动态择模' : loss ? '亏损预警' : dist ? '收益分布' : env ? '市场与行业' : scan ? '14:45 尾盘变化' : continuation ? '量价延续与上涨识别' : staged ? '分段收益与方向融合' : available && risk ? '涨跌风险对照' : '净收益排序'} · 原扫描 {study.count} 只</b>
      <span>{study.computedAt.slice(11, 19)} {study.origin === 'LATE' ? '超时，仅供回看' : '冻结'} · 往返 {study.costBps} bp · 验证中</span></header>
    {study.distributionError && <p role="alert">该窗口未能计算收益分布。</p>}
    {study.lossGuardError && <p role="alert">该窗口未能计算亏损预警。</p>}
    {study.regimeError && <p role="alert">该窗口未能计算动态择模概率。</p>}
    {(study.regime || study.lossGuard || study.distribution || study.staged || study.continuation || study.scanPath || study.environment) && <div className="overnight-window-filter" role="group" aria-label="预测方法">
      <button type="button" aria-pressed={!regime && !loss && !dist && !staged && !continuation && !scan && !env} onClick={() => setMethod('original')}>原 V2 排序</button>
      {study.distribution && <button type="button" aria-pressed={dist} onClick={() => setMethod('distribution')}>收益分布</button>}
      {study.lossGuard && <button type="button" aria-pressed={loss} onClick={() => setMethod('loss')}>亏损预警</button>}
      {study.regime && <button type="button" aria-pressed={regime} onClick={() => setMethod('regime')}>动态择模</button>}
      {study.staged && <button type="button" aria-pressed={staged} onClick={() => { setMethod('staged'); setRisk(false); }}>分段与融合</button>}
      {study.scanPath && <button type="button" aria-pressed={scan} onClick={() => setMethod('scan')}>尾盘变化</button>}
      {study.environment && <button type="button" aria-pressed={env} onClick={() => setMethod('environment')}>市场与行业</button>}
      {study.continuation && <button type="button" aria-pressed={continuation} onClick={() => setMethod('continuation')}>上涨识别</button>}
    </div>}
    {regime && study.regime ? <RegimeRanking study={study.regime} job={job} onSelect={onSelect} />
      : loss && study.lossGuard ? <LossRanking study={study.lossGuard} job={job} onSelect={onSelect} />
      : dist && study.distribution ? <DistributionRanking data={study.distribution} job={job} onSelect={onSelect} />
      : env ? <EnvironmentRanking job={job} onSelect={onSelect} /> : scan ? <ScanRanking job={job} onSelect={onSelect} /> : continuation ? <ContinuationRanking job={job} onSelect={onSelect} /> : <>
    {!staged && <p>按次日扣费收益的相对名次训练。预估收益由独立回归模型计算，最高排名也可能亏损。方向校准以次日收盘相对决策价计算。</p>}
    <div className="overnight-window-filter" role="group" aria-label="V2 退出时点">
      {(Object.keys(horizonLabels) as ExitHorizon[]).map(t => <button key={t} type="button" aria-pressed={target === t && !(risk && available)}
        onClick={() => { setTarget(t); setRisk(false); }}>{horizonLabels[t]}</button>)}
      {!staged && available && <button type="button" aria-pressed={risk} onClick={() => setRisk(true)}>10:00 涨跌风险对照</button>}
      {!staged && <span>训练 {result.days} 日 / {result.samples} 条 · 结算截至 {result.through?.replace('T', ' ').slice(0, 16) ?? '暂无'}</span>}
    </div>
    {staged ? <OvernightStagedRanking job={job} target={target} onSelect={onSelect} /> : <>
    {available && risk && <p>按收盘上涨概率和次日 10 点低下行风险的分位数等权排序。缺项按中性分位计。此规则在查看首轮回放后提出。</p>}
    {selected.length ? <table><thead><tr><th>排名 / 股票</th><th>预估扣费收益</th><th>亏损 ≥ 2% 概率</th>
      <th>收盘上涨概率 · 原值 → 校准</th>{result.preferred && <th>{family[result.preferred]}参考</th>}</tr></thead>
      <tbody>{selected.map((r, i) => {
        const d = direction.get(r.code);
        return <tr key={r.reportId}><th><button type="button" onClick={() => onSelect(r.code)}>{i + 1}　{job.candidates?.find(c => c.instrumentCode === r.code)?.instrumentName ?? r.code}</button>
          <small>{r.code}</small></th><td data-change={Math.sign(r.expected)}>{percent(r.expected)}</td>
          <td>{probability(r.lossProbability)}</td><td>{d ? `${probability(d.original)} → ${probability(d.calibrated)}` : '校准样本不足'}</td>
          {result.preferred && <td>{r.referenceEstimate == null ? '无估计' : percent(r.referenceEstimate)}</td>}</tr>;
      })}</tbody></table> : <p>有效样本不足或收益无区分度。至少需要 {result.minimumDays} 个训练日，每日至少 6 个结算样本，当前至少 3 只。</p>}
    {result.preferred && <p>参考模型按 {result.pairedDays} 个同窗配对日的平均绝对误差和前三收益选取。</p>}
    </>}
    </>}
  </section>;
}

function RecentHoldingCalls({ days }: { days: NonNullable<ShadowSummary['recentHoldings']> }) {
  const counts = (items: typeof days) => {
    const observations = items.flatMap(day => day.observations);
    const up = observations.filter(row => row.actualUp);
    const hits = observations.filter(row => (row.probability >= .5) === row.actualUp).length;
    return <>
      <td>{observations.length ? `${hits} / ${observations.length}` : '无有效配对'}</td>
      <td>{up.length}</td>
      {[1, 0, -1].map(band => <td key={band}>{up.filter(row => directionBand(row.probability) === band).length}</td>)}
    </>;
  };
  const total = (key: 'baseline' | 'exDate' | 'pending' | 'unchecked') => days.reduce((n, d) => n + d[key], 0);
  return <section aria-label="盘后上涨漏判复核">
    <p>近五个到期交易日 · {days.length} 日有盘后前向记录。按 50% 判断涨或不涨，另核对实际上涨时页面给出的判断。</p>
    <table aria-label="盘后逐日方向与实际上涨分布"><thead><tr>
      <th>信号 → 收盘</th><th>方向命中（50%）</th><th>实际上涨</th><th>判为偏涨</th><th>不明确</th><th>判为偏跌</th>
    </tr></thead><tbody>
      {days.map(day => <tr key={day.day}><th scope="row">{day.day.slice(5)} → {day.target.slice(5)}</th>{counts([day])}</tr>)}
      <tr><th scope="row">合计 / 只次</th>{counts(days)}</tr>
    </tbody></table>
    <p>上涨概率 ≥ 55% 为偏涨，≤ 45% 为偏跌。排除仅历史比例 {total('baseline')} 只次、除权 {total('exDate')} 只次、待结算 {total('pending')} 只次。
      {total('unchecked') > 0 && `已计入的 ${total('unchecked')} 只次缺独立除权核验，按收盘价暂计。`}</p>
  </section>;
}

export function ShadowPerformance({ data, mode }: { data: OvernightQuantEvaluation; mode: OvernightMode }) {
  const study = data.shadow;
  const tail = mode === 'TAIL_ENTRY';
  const [origin, setOrigin] = useState<'forward' | 'replay'>();
  const [k, setK] = useState(3);
  const [cutoff, setCutoff] = useState('14:30');
  const [method, setMethod] = useState<Method>('staged');
  if (!study) {
    return data.shadowError ? <p role="alert">V2 统计读取失败，保留原研究结果。</p> : null;
  }
  const selected = study[origin ?? (study.forward.start ? 'forward' : 'replay')] ?? study.forward;
  const window = tail ? cutoff : '15:00';
  const staged = method === 'staged' && !!selected.stagedVersion;
  const continuation = method === 'continuation' && !!selected.continuationVersion;
  const scan = window === '14:45' && method === 'scan' ? selected.scanPath : undefined;
  const supportsRegime = study.forward.regime || study.replay?.regime || selected.regimeError;
  const regime = method === 'regime' && !!supportsRegime;
  const supportsLoss = study.forward.lossGuard || study.replay?.lossGuard || selected.lossGuardError;
  const loss = method === 'loss' && !!supportsLoss;
  const supportsDistribution = study.forward.distribution || study.replay?.distribution || selected.distributionError;
  const dist = method === 'distribution' && !!supportsDistribution;
  const supportsEnv = study.forward.environmentVersion || study.replay?.environmentVersion;
  const env = method === 'environment' && !!supportsEnv;
  const period = env ? selected.environments?.[window] : scan ?? (continuation ? selected.continuationAudits?.[window] : selected);
  const detailed = staged || continuation;
  const label = staged ? '融合' : '校准';
  const d = (staged ? selected.stagedDirections : selected.directions)?.find(row => row.cutoff === window);
  const order = env ? ['envBase', 'envIndustry', 'envPool'] : scan ? ['scanBase', 'scanControl', 'scanPath'] : continuation ? ['continuationBase', 'continuation'] : staged
    ? ['stagedBase', 'staged', 'gapBase', 'gap'] : ['base', 'selected', 'riskBase', 'risk'];
  const groups = selected.groups.filter(g => g.k === k && g.cutoff === window && order.includes(g.method));
  const maxSpread = Math.max(.0001, ...groups.map(g =>
    g.shadow != null && g.original != null ? Math.abs(g.shadow - g.original) : 0));
  const books = selected.accounts.filter(a => a.cutoff === window && order.includes(a.method))
    .sort((a, b) => order.indexOf(a.method) - order.indexOf(b.method));
  return <section className="overnight-factor-panel overnight-shadow" aria-label="V2 预测检验">
    <header><b>V2 预测检验 · {selected.origin === 'FORWARD' ? '前向冻结' : '历史回放'}</b>
      <span>{regime ? `${window} · 动态择模` : loss ? `${window} → 次日 10:00 · 亏损预警` : dist ? `${window} · 收益分布` : period?.start ? `${period.start} — ${period.end}` : '等待首个窗口'} · 统计截至 {selected.through.slice(0, 16).replace('T', ' ')}</span></header>
    <div className="overnight-window-filter" role="group" aria-label="检验来源和决策时间">
      <button type="button" aria-pressed={selected.origin === 'FORWARD'} onClick={() => setOrigin('forward')}>前向冻结</button>
      {study.replay && <button type="button" aria-pressed={selected.origin === 'REPLAY'} onClick={() => setOrigin('replay')}>历史回放</button>}
      {tail && ['14:30', '14:45'].map(t => <button type="button" key={t} aria-pressed={cutoff === t} onClick={() => setCutoff(t)}>{t}</button>)}
      {supportsDistribution && <button type="button" aria-pressed={dist} onClick={() => setMethod('distribution')}>收益分布</button>}
      {supportsLoss && <button type="button" aria-pressed={loss} onClick={() => setMethod('loss')}>亏损预警</button>}
      {supportsRegime && <button type="button" aria-pressed={regime} onClick={() => setMethod('regime')}>动态择模</button>}
      {selected.stagedVersion && <button type="button" aria-pressed={staged} onClick={() => setMethod('staged')}>分段与融合</button>}
      {selected.continuationVersion && <button type="button" aria-pressed={continuation} onClick={() => setMethod('continuation')}>上涨识别</button>}
      {window === '14:45' && selected.scanPath &&
        <button type="button" aria-pressed={!!scan} onClick={() => setMethod('scan')}>尾盘变化</button>}
      {supportsEnv && <button type="button" aria-pressed={env} onClick={() => setMethod('environment')}>市场与行业</button>}
      {(selected.stagedVersion || selected.continuationVersion || scan || supportsEnv || supportsDistribution || supportsLoss || supportsRegime) &&
        <button type="button" aria-pressed={!regime && !loss && !dist && !detailed && !scan && !env} onClick={() => setMethod('original')}>原 V2 实验</button>}
      <span>{selected.origin === 'REPLAY' ? '设计已参考回放，待新交易日验证。' : '仅统计按时冻结的独立预测。'}</span>
    </div>
    {regime ? <RegimePerformance study={selected} cutoff={window} />
      : loss ? <LossPerformance study={selected} cutoff={window} />
      : dist ? <DistributionPerformance study={selected} cutoff={window} />
      : env ? <EnvironmentPerformance data={selected.environments?.[window]} cutoff={window} /> : scan ? <ScanPerformance study={scan} /> : continuation ? <ContinuationPerformance study={selected} cutoff={window} /> : d ? <><div className="on-quality" aria-label="次日收盘方向">
      <div><small>次日收盘方向 · {window}</small><b>{d.days} 日 / {d.count} 条</b></div>
      <div><small>实际上涨率</small><b>{probability(d.actualUp)}</b></div>
      <div><small>方向命中率 · 原值 → {label}</small>
        <b>{probability(d.originalHit)} <i>→</i> <em>{probability(d.shadowHit)}</em></b></div>
      <div><small>Brier 误差 · 原值 → {label}</small>
        <b>{d.original.toFixed(4)} <i>→</i> <em>{d.shadow.toFixed(4)}</em></b></div>
    </div>
      {staged && <div className="on-blend-stats">
        <span>全判不涨命中率 <b>{probability(1 - d.actualUp)}</b></span>
        <span>沿用原值 <b>{d.fallback ?? 0} / {d.count} 条</b></span>
        <span>上涨识别率（{d.recallDays} 日） <b>{probability(d.originalRecall)} → {probability(d.shadowRecall)}</b></span>
        {tail && <span>概率前三实际上涨占比（{d.topDays ?? 0} / {d.topWindows ?? 0} 日） <b>{probability(d.originalTop)} → {probability(d.shadowTop)}</b></span>}
      </div>}
      <p>交易日等权，涨跌阈值 50%。Brier 越低越好。{staged && '少于两项有效预测时沿用原值并计入统计。识别率仅计有上涨的日子。'}
        {staged && tail && '前三按共同模型样本排名，排除仅有历史比例的股票。'}</p></> : <p>该时点暂无已结算的方向配对。</p>}
    {!tail && staged && selected.origin === 'FORWARD' && !!selected.recentHoldings?.length &&
      <RecentHoldingCalls days={selected.recentHoldings} />}
    {tail && !regime && !loss && !dist && !scan && !env && <><div className="overnight-window-filter" role="group" aria-label="排名范围">
      {[1, 3, 5].map(n => <button type="button" key={n} aria-pressed={k === n} onClick={() => setK(n)}>前 {n} 名</button>)}
      <span>同一批候选 · 日均等权 · 未完整结算的组合不补位</span></div>
      {groups.length ? <table><thead><tr><th>次日退出 / 方法</th><th>配对 / 窗口</th><th>原榜扣费</th><th>实验扣费</th><th>差额 / 百分点</th><th>盈利比例 · 原 → 新</th>{detailed && <><th>领先日</th><th>去最佳日差额</th></>}</tr></thead>
        <tbody>{groups.map(g => {
          const delta = g.shadow != null && g.original != null ? (g.shadow - g.original) * 100 : null;
          return <tr key={g.target + g.method}><th>{horizonLabels[g.target]} · {methods[g.method]}</th><td>{g.paired} / {g.windows}</td>
            <td data-change={Math.sign(g.original ?? 0)}>{percent(g.original)}</td><td data-change={Math.sign(g.shadow ?? 0)}>{percent(g.shadow)}</td>
            <td data-change={Math.sign(delta ?? 0)} className="on-delta">
              {delta != null && <span aria-hidden="true"><i style={{ width: Math.abs(delta) / maxSpread / 2 + '%' }} /></span>}
              {delta == null ? '待结算' : `${delta > 0 ? '+' : ''}${delta.toFixed(detailed ? 3 : 2)}`}</td>
            <td>{g.paired ? `${probability(g.originalWinRate)} → ${probability(g.winRate)}` : '待结算'}</td>
            {detailed && <><td>{g.betterDays ?? '—'} / {g.paired}</td><td data-change={Math.sign(g.worstLeaveOneOut ?? 0)}>
              {g.worstLeaveOneOut == null ? '样本不足' : `${g.worstLeaveOneOut > 0 ? '+' : ''}${(g.worstLeaveOneOut * 100).toFixed(3)}`}
            </td></>}</tr>;
        })}</tbody></table> : <p>暂无符合该排名范围的窗口。</p>}
      <p>原榜按共同候选的分时预计收益排序。上表用决策后 5 分钟的开盘价代理入场，按档案费率扣费。</p>
      {detailed && <p>{staged ? '仅按开盘组使用开盘预测排序，在表中指定时点退出。' : '量价排序仅比较次日 10 点，未核验的股票保留原位。'}去最佳日差额指剔除改善最大的一天后，其余配对日的平均收益差，单位为百分点。</p>}
    </>}
    {tail && !regime && !loss && !dist && (scan || env || k === 3) && books.length > 0 && <ShadowAccounts books={books} labels={methods} />}
  </section>;
}
