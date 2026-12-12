import { useState } from 'react';
import { percent } from './OvernightHorizons';
import { PairedRankings } from './OvernightPairedRankings';
import type { EnvironmentSummary } from './overnightShadowTypes';
import type { OvernightAutomationJob } from './overnightTypes';

const labels: Record<string, string> = {
  BROAD_UP: '普涨', BROAD_DOWN: '普跌', MIXED: '分化',
  LEADING: '行业领先', LAGGING: '行业落后', DIVERGENT: '行业分歧',
  MOMENTUM: '量价强势', PRICE_STRENGTH: '价格强度', BROAD_RESEARCH: '分散观察',
};
const rate = (v?: number | null) => v == null ? '无样本' : `${(100 * v).toFixed(1)}%`;
const error = (v?: number | null) => v == null ? '待结算' : v.toFixed(4);
const tabs = { direction: '方向对照', regimes: '市场状态', industries: '行业联动', lanes: '候选来源' } as const;

function DirectionComparison({ data, tail }: { data: EnvironmentSummary; tail: boolean }) {
  const { marketUp, industryUp, calibrated } = data;
  if (!marketUp || !industryUp || !calibrated) {
    return <p>等待次日收盘方向结算。</p>;
  }
  return <>
    <table aria-label="市场与行业方向对照"><thead><tr>
      <th>次日收盘 · {calibrated.days} 日 / {calibrated.count} 条</th><th>命中率</th><th>上涨识别率</th>
      <th>未涨中误报</th><th>Brier 误差 ↓</th><th>较原值</th>
    </tr></thead><tbody>{([['原预测', marketUp, 'original'], ['加入市场', marketUp, 'shadow'],
      ['再加行业', industryUp, 'shadow'], ['再加来源', calibrated, 'shadow']] as const)
      .slice(0, tail ? 4 : 3).map(([name, m, field]) => {
        const change = m[field] - m.original;
        return <tr key={name}><th>{name}</th><td>{rate(m[`${field}Hit`])}</td>
          <td>{rate(m[`${field}Recall`])} · {m.recallDays} 日</td>
          <td>{rate(m[`${field}FalsePositive`])} · {m[`${field}FalsePositiveDays`]} 日</td>
          <td>{error(m[field])}</td><td>{field === 'original' ? '基准' : `${change > 0 ? '+' : ''}${change.toFixed(4)}`}</td></tr>;
      })}</tbody></table>
    <p>按交易日等权，概率达到 50% 判涨。Brier 越低越好。识别率只计有上涨的日期，误报率只计有未涨的日期。</p>
  </>;
}

function Breakdown({ data, group, tail }: {
  data: EnvironmentSummary; group: Exclude<keyof typeof tabs, 'direction'>; tail: boolean;
}) {
  const relative = tail && group !== 'regimes';
  return <>
    <table aria-label={tabs[group] + '分组表现'}><thead><tr>
      <th>{tabs[group]}</th><th>天数 / 条数</th><th>实际上涨率</th><th>Brier · 原 → 实验</th>
      {tail && <th>10:00 扣费</th>}{relative && <th>较同日全池 / 百分点</th>}
    </tr></thead><tbody>{data[group].map(r => <tr key={r.name}>
      <th>{labels[r.name] ?? (group === 'industries' ? '同行覆盖不足' : '来源缺失')}</th>
      <td>{r.windows} / {r.count}</td><td>{rate(r.actualUp)} · {r.actualUpDays} 日</td>
      <td>{error(r.original)} → {error(r.shadow)}</td>
      {tail && <td data-change={Math.sign(r.net ?? 0)}>{r.net == null ? '待结算' : percent(r.net)} · {r.netDays} 日</td>}
      {relative && <td data-change={Math.sign(r.relativeNet ?? 0)}>{r.relativeNet == null ? '无完整日'
        : `${r.relativeNet > 0 ? '+' : ''}${(r.relativeNet * 100).toFixed(3)} · ${r.relativeNetDays} 日`}</td>}
    </tr>)}</tbody></table>
    <p>{group === 'regimes' ? '市场上涨占比 ≥ 60% 为普涨，≤ 40% 为普跌，其余为分化。仅列有样本的状态。'
      : group === 'industries' ? '剔除个股自身后，同行均涨幅与上涨占比同时高于市场为领先，同时低于为落后，其余为分歧。'
        : '只比较原扫描已入选且有报告的股票，无法评价未入选股票。'}
      {relative && ' 同日差额只统计全池均已结算的交易日。'}</p>
  </>;
}

export function EnvironmentPerformance({ data, cutoff }: { data?: EnvironmentSummary; cutoff: string }) {
  const [tab, setTab] = useState<keyof typeof tabs>('direction');
  const tail = cutoff !== '15:00';
  const group = !tail && tab === 'lanes' ? 'direction' : tab;
  if (!data) {
    return <p>等待 {cutoff} 的市场与行业对照。需有决策前行情和至少 8 个训练日，每日至少 {tail ? 6 : 1} 条有效记录。</p>;
  }
  const { latest, directionFit, rankFit, calibrated } = data;
  return <>
    <div className="on-quality" aria-label="市场与行业概览">
      <div><small>{cutoff} · {data.windows} 日 · 同行覆盖</small><b>{data.covered} / {data.count} 条</b></div>
      <div><small>{latest.receivedAt.slice(5, 16).replace('T', ' ')} · {latest.quotes} 只</small>
        <b>{labels[latest.regime]} <i>·</i> {rate(latest.breadth)} 涨</b></div>
      <div><small>次日实际上涨率</small><b>{rate(calibrated?.actualUp)}</b></div>
      <div><small>Brier 误差 · 原值 → 实验</small><b>{error(calibrated?.original)} <i>→</i> <em>{error(calibrated?.shadow)}</em></b></div>
    </div>
    <div className="overnight-window-filter" role="group" aria-label="分组检验">
      {(Object.keys(tabs) as (keyof typeof tabs)[]).filter(t => tail || t !== 'lanes').map(t =>
        <button type="button" key={t} aria-pressed={group === t} onClick={() => setTab(t)}>{tabs[t]}</button>)}
      <span>按{cutoff} 参考价判断次日收盘涨跌</span>
    </div>
    {group === 'direction' ? <DirectionComparison data={data} tail={tail} /> : <Breakdown data={data} group={group} tail={tail} />}
    <details className="on-continuation-audit"><summary>最近一次训练 · 方向 {directionFit.days} 日 / {directionFit.samples} 条
      {tail && ` · 排序 ${rankFit.days} 日 / ${rankFit.samples} 条`}</summary>
      <p>方向标签截至 {directionFit.through.slice(0, 16).replace('T', ' ')}。仅用同一时点和费率的历史记录，至少 8 日，每日至少 {tail ? 6 : 1} 条。
        行业需至少 5 个同行且行情覆盖达到 75%。无行业数据时跳过该项修正。各项修正按 12 个零调整日收缩。</p>
    </details>
    {tail && <><PairedRankings groups={data.groups} label="行业与来源扣费收益" control="加行业" full="再加来源" />
      <p>按 {cutoff === '14:30' ? '14:35' : '14:50'} 开盘价代理入场，三组同日配对，缺价不补位。末两列比较完整实验与原榜，末列去掉改善最大的一天。</p></>}
  </>;
}

export function EnvironmentRanking({ job, onSelect }: { job: OvernightAutomationJob; onSelect: (code: string) => void }) {
  const [direction, setDirection] = useState(false);
  const study = job.shadowStudy?.environment;
  if (!study) {
    return null;
  }
  const { market, peerRanking, ranking } = study;
  const rows = direction ? [...study.rows].sort((a, b) => b.calibrated - a.calibrated || a.code.localeCompare(b.code)) : ranking;
  const peer = new Map(peerRanking?.map((r, i) => [r.reportId, i + 1]));
  return <>
    <div className="overnight-window-filter" role="group" aria-label="环境排序">
      <button type="button" aria-pressed={!direction} onClick={() => setDirection(false)}>10:00 扣费排名</button>
      <button type="button" aria-pressed={direction} onClick={() => setDirection(true)}>收盘上涨概率</button>
      <span>{market.receivedAt.slice(11, 19)} 快照 · {labels[market.regime]} · {market.quotes} 只中 {rate(market.breadth)} 上涨 · 平均 {percent(market.mean)}</span>
    </div>
    <p>剔除个股自身后，同行不足 5 只或覆盖低于 75% 时跳过行业修正。扣费名次仅列有原始收益估计的股票。</p>
    {rows?.length ? <table aria-label="市场与行业明细"><thead><tr>
      <th>排名 / 股票</th><th>候选来源</th><th>同行 · 有效 / 总数</th><th>同行均涨幅</th>
      <th>上涨概率 · 原 → 市场 → 行业 → 来源</th><th>仅加行业名次</th>
    </tr></thead><tbody>{rows.map((r, i) => <tr key={r.reportId}>
      <th><button type="button" onClick={() => onSelect(r.code)}>{i + 1}　{job.candidates?.find(c => c.instrumentCode === r.code)?.instrumentName ?? r.code}</button>
        <small>{r.code}</small></th><td>{labels[r.lane ?? ''] ?? '未记录'}</td>
      <td title={r.industry?.industries.join('、')}>{r.industry ? `${labels[r.industry.tone]} · ${r.industry.peers} / ${r.industry.universe}` : '同行覆盖不足'}</td>
      <td data-change={Math.sign(r.industry?.mean ?? 0)}>{percent(r.industry?.mean)}</td>
      <td>{[r.original, r.marketUp, r.industryUp, r.calibrated].map(rate).join(' → ')}</td>
      <td>{peer.get(r.reportId) ?? '无扣费估计'}</td>
    </tr>)}</tbody></table> : <p>该窗口没有可用的扣费排名。</p>}
  </>;
}
