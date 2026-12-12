import { useState } from 'react';
import type { DailyInputs, EstimateFamily, ExitHorizon, HorizonEstimates, OvernightAutomationJob, OvernightReport } from './overnightTypes';

export const horizonLabels = { OPEN: '开盘', '10:00': '10:00', '14:30': '14:30', CLOSE: '收盘' };
const horizons = Object.keys(horizonLabels) as ExitHorizon[];
const families: Record<EstimateFamily, string> = { DAILY_MINUTE: '日线＋分钟研究模型', JOINT: '联合分时模型', LOCAL: '个股分时模型' };
export const percent = (n?: number | null) => n == null ? '—' : `${n > 0 ? '+' : ''}${(100 * n).toFixed(2)}%`;
const dailyNames = { relative_momentum_20: '20 日动量', volatility_20: '20 日日波动', amount_ratio_20: '成交额比' };

export function estimatedReturn(estimates?: Partial<Record<EstimateFamily, number>>) {
  for (const family of ['DAILY_MINUTE', 'JOINT', 'LOCAL'] as const) {
    if (estimates?.[family] != null) {
      return `${percent(estimates[family])} · ${families[family]}`;
    }
  }
  return '暂无个股估计';
}

export function DailyReading({ data }: { data?: DailyInputs }) {
  if (!data) { return null; }
  if (!data.values) { return <p>决策时点缺少完整的个股日线因子。</p>; }
  return <p>因子日期 {data.day} · {data.source === 'QFQ' ? '前复权日线' : '盘后包逐日收益衔接'}
    {data.origin === 'REPLAY' && ' · 按当时可用数据回放'}<br />
    20 日动量 {percent(data.values.relative_momentum_20)}　20 日日波动 {percent(data.values.volatility_20)}　成交额比 {data.values.amount_ratio_20?.toFixed(2)} 倍</p>;
}

export function HorizonReadings({ report, estimates, daily }: { report?: OvernightReport; estimates?: HorizonEstimates; daily?: DailyInputs }) {
  const rows = horizons.map(target => {
    const t = report?.targets.find(r => r.target === target);
    const measured = report?.outcome?.targets.find(r => r.target === target)?.actualNetReturn;
    const stored = estimates?.[target];
    return { target, t, measured, dailyReturn: t?.factorForecast?.expectedNetReturn ?? stored?.DAILY_MINUTE,
      joint: t?.joint?.expectedNetReturn ?? stored?.JOINT,
      local: (t?.probabilitySource === 'CALIBRATED_MODEL' ? t.expectedNetReturn : undefined) ?? stored?.LOCAL };
  });
  if (!daily && !report?.jointResearch?.dailyInputs && rows.every(r => r.dailyReturn == null && r.joint == null && r.local == null)) { return null; }
  return <section className="overnight-factor-panel"><header><b>次日分时研判</b><span>扣费收益 · 价格代理{report && ` · 成本 ${report.costBps} bp`}</span></header>
    <DailyReading data={daily ?? report?.jointResearch?.dailyInputs} />
    <table><thead><tr><th>退出时点</th><th>日线＋分钟估计</th><th>联合模型估计</th><th>个股模型估计</th><th>实际扣费</th></tr></thead>
      <tbody>{rows.map(r => <tr key={r.target}><th>{horizonLabels[r.target]}</th><td>{percent(r.dailyReturn)}</td><td>{percent(r.joint)}</td><td>{percent(r.local)}</td><td>{percent(r.measured)}</td></tr>)}</tbody></table>
    {rows.some(r => r.t?.factorForecast) && <details><summary>日线因子如何影响各时点的估计</summary>
      {rows.map(({ target, t }) => { const f = t?.factorForecast;
        return f && <p key={target}>{horizonLabels[target]} · 历史配对 {f.sampleCount} 天 · {f.contributions
          ? (Object.keys(dailyNames) as Array<keyof typeof dailyNames>).map(k => `${dailyNames[k]} ${((f.contributions?.[k] ?? 0) * 100).toFixed(2)} 个百分点`).join('　')
          : `至少需要 ${f.minimumDays} 天`}</p>;
      })}</details>}
  </section>;
}

const laneNames: Record<string, string> = {
  STABLE_TREND: '稳健动量', REVERSAL: '超跌回升', PULLBACK: '缩量回踩', BREAKOUT: '放量突破', INDUSTRY: '强行业领涨',
};

export function HorizonRanking({ job, onSelect }: { job: OvernightAutomationJob; onSelect: (code: string) => void }) {
  const [target, setTarget] = useState<ExitHorizon>('10:00');
  const [arm, setArm] = useState<'base' | 'expanded'>('base');
  const [showAll, setShowAll] = useState(false);
  const s = job.sourceStudy;
  if (!s) { return null; }
  const result = s.targets[target];
  const rows = result[arm];
  const additions = new Set(s.extra.map(r => r.instrumentCode));
  const byCode = new Map([...job.results ?? [], ...job.extraResults ?? []].map(r => [r.instrumentCode, r]));
  const covered = s[arm].filter(c => byCode.get(c)?.dailyInputs?.values).length;
  return <section className="overnight-factor-panel">
    <header><b>按次日退出时点选股</b><span>{s.origin === 'FORWARD' ? '名单与预测当时冻结' : s.origin === 'LATE' ? '扩展任务超时 · 仅显示按时预测' : '原扫描预测已冻结 · 候选扩展为历史回放'}</span></header>
    <div className="overnight-window-filter" role="group" aria-label="次日退出时点">{horizons.map(h =>
      <button type="button" key={h} aria-pressed={target === h} onClick={() => setTarget(h)}>{horizonLabels[h]}</button>)}</div>
    <div className="overnight-window-filter" role="group" aria-label="候选来源">{(['base', 'expanded'] as const).map(a =>
      <button type="button" key={a} aria-pressed={arm === a} onClick={() => setArm(a)}>{a === 'base' ? '原扫描' : '原扫描＋量化池'} · {s[a].length} 只</button>)}
      <span>个股日线覆盖 {covered} / {s[arm].length} · {result.family ? families[result.family] : '缺少分时估计'}</span></div>
    {rows.length > 0 && <table><thead><tr><th>名次 / 股票</th><th>来源</th><th>预计扣费收益</th><th>20 日动量</th><th>20 日日波动</th><th>成交额比</th></tr></thead>
      <tbody>{(showAll ? rows : rows.slice(0, 6)).map((r, i) => { const f = byCode.get(r.code)?.dailyInputs?.values;
        return <tr key={r.code}><th scope="row"><button type="button" onClick={() => onSelect(r.code)}>{i + 1}　{r.name ?? r.code}</button><small>{r.code}</small></th>
          <td>{additions.has(r.code) ? '量化池补入' : '原扫描'}</td><td data-change={Math.sign(r.expected)}>{percent(r.expected)}</td>
          <td>{percent(f?.relative_momentum_20)}</td><td>{percent(f?.volatility_20)}</td><td>{f?.amount_ratio_20?.toFixed(2) ?? '—'}</td></tr>;
      })}</tbody></table>}
    {rows.length > 6 && <button type="button" onClick={() => setShowAll(!showAll)}>{showAll ? '收起' : `查看全部 ${rows.length} 只`}</button>}
    {arm === 'expanded' && <><p>研究池 {s.poolDay ?? '尚无可用快照'} · {s.poolVersion
      ? `${s.universeSource === 'TDX' ? '日线包' : '发现池'}覆盖 ${s.universeSize} 只，分策略提名 ${s.nominatedCount} 只`
      : '按 20 日动量与低波动综合排名'}，经尾盘行情与流动性筛选，替换原名单末尾 {s.extra.length} 只。</p>
      {s.extra.length > 0 && <table><thead><tr><th>量化池补入</th><th>入选依据</th><th>行情时刻</th><th>20 日动量</th><th>20 日日波动</th></tr></thead><tbody>
        {s.extra.map(r => <tr key={r.instrumentCode}><th>{r.instrumentName}<small>{r.instrumentCode}</small></th><td>{laneNames[r.lane ?? ''] ?? '动量与低波动'}{r.industry && <small>{r.industry}</small>}</td><td>{r.quoteAt.slice(11, 19)}</td>
          <td>{percent(r.momentum)}</td><td>{percent(r.volatility)}</td></tr>)}</tbody></table>}
      {s.origin === 'REPLAY' && <p>补入股票当时没有冻结分时预测。此窗口仅可查看补入名单和原扫描排序。</p>}</>}
    {s.origin === 'FORWARD' && <p>同窗前三等权实际扣费收益　原扫描 {percent(result.settled?.base)}　加入量化池 {percent(result.settled?.quant)}
      {!result.settled && ' · 暂无完整配对'}</p>}
    {!rows.length && !(s.origin === 'REPLAY' && arm === 'expanded') && <p>该时点暂无可排序的个股收益估计。</p>}
  </section>;
}
