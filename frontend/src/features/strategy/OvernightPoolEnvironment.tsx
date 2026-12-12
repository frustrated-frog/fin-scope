import { useState } from 'react';
import { percent } from './OvernightHorizons';
import { poolMissing } from './overnightPoolPresentation';
import type { AdaptiveDay, AdaptiveSummary, RiskDay, RiskStage, RiskSummary } from './overnightPoolTypes';

const titles = { balanced: '原风险模型', market: '加入市场', industry: '再加行业', flow: '再加资金' };
const stages = Object.keys(titles) as RiskStage[];
const regimes = { ALL: '全部市场', BROAD_UP: '普涨', MIXED: '分化', BROAD_DOWN: '普跌' };
const rate = (v: number) => (v * 100).toFixed(1) + '%';
const signed = (v: number, precision = 3) => (v > 0 ? '+' : '') + v.toFixed(precision);

function GroupResults({ group }: { group: AdaptiveSummary['groups'][number] }) {
  const { arms, paired, windows, count, evaluated, importedLater } = group;
  const { balanced, flow } = arms;
  return <>
    <div className="on-quality" aria-label="环境实验概览">
      <div><small>{regimes[group.regime]} · 完整核验 / 可比窗口</small><b>{paired} / {windows} 日</b></div>
      <div><small>同一批候选 · 概率核验</small><b>{count ? `${evaluated} 日 / ${count} 条` : '等待核验'}</b></div>
      <div><small>大涨 Brier · 原模型 → 完整模型</small><b>{count
        ? <>{balanced.upBrier?.toFixed(4)} <i>→</i> <em>{flow.upBrier?.toFixed(4)}</em></> : '等待核验'}</b></div>
      <div><small>大跌 Brier · 原模型 → 完整模型</small><b>{count
        ? <>{balanced.downBrier?.toFixed(4)} <i>→</i> <em>{flow.downBrier?.toFixed(4)}</em></> : '等待核验'}</b></div>
    </div>
    {windows > 0 && <table aria-label="四组环境模型同日对照">
      <thead><tr><th>逐层加入</th><th>大涨误差</th><th>大跌误差</th><th>换股 / 条</th>
        <th>大涨 / 条</th><th>大跌 / 条</th><th>日均涨跌幅</th><th>去最佳日差额 / 百分点</th></tr></thead>
      <tbody>{stages.map(stage => {
        const arm = arms[stage];
        return <tr key={stage}><th>{titles[stage]}</th>
          <td>{arm.upBrier?.toFixed(4) ?? '待核验'}</td><td>{arm.downBrier?.toFixed(4) ?? '待核验'}</td>
          <td>{stage === 'balanced' ? '基准' : arm.changed ?? '待核验'}</td>
          <td data-change="1">{arm.up ?? '待核验'}</td><td data-change="-1">{arm.down ?? '待核验'}</td>
          <td data-change={Math.sign(arm.mean ?? 0)}>{arm.mean == null ? '待核验' : signed(arm.mean * 100) + '%'}</td>
          <td data-change={Math.sign(arm.withoutBest ?? 0)}>{stage === 'balanced' ? '—'
            : arm.withoutBest == null ? '不足两日' : signed(arm.withoutBest * 100)}</td>
        </tr>;
      })}</tbody>
    </table>}
    {importedLater > 0 && <p className="on-flow-replay">{importedLater} 日的资金档案在决策后才同步，按工作台原发布时间回放，仅供历史研究。</p>}
  </>;
}

export function EnvironmentRows({ day, study, live = false }: { day: RiskDay; study: AdaptiveDay; live?: boolean }) {
  const [choice, setChoice] = useState<RiskStage>('flow');
  const stage = study.stages.includes(choice) ? choice : study.stages[study.stages.length - 1];
  const rows = study.rows.flatMap(row => {
    const estimate = row.estimates[stage];
    return estimate ? [{ row, estimate }] : [];
  }).sort((a, b) => a.estimate.rank - b.estimate.rank);
  const { coverage, previous } = study;
  return <>
    <div className="overnight-window-filter" role="group" aria-label="环境模型名单">
      {study.stages.map(s => <button type="button" key={s} aria-pressed={stage === s} onClick={() => setChoice(s)}>{titles[s]}</button>)}
      <span>{regimes[study.regime]} · {study.quotes} 只 · 上涨占比 {rate(study.breadth)} · 均值 {percent(study.mean)}</span>
    </div>
    <p>取数 {day.asOf.slice(11, 16)} · 训练标签截至 {day.trainingThrough} · 候选 {coverage.market?.count} 条 · 同行 {coverage.industry ? coverage.industry.count + ' 条' : '未启用'} · 资金 {coverage.flow ? coverage.flow.count + ' 条' : '未启用'}
      {previous ? ` · ${previous} 行业净流入 · ${study.flowAt?.slice(11, 16)} 发布` : ' · 缺上一交易日行业资金'}。{study.stages.length < 4 && '本日只展示已完成的层级。'}个股数据缺失时沿用上一层概率。</p>
    <table className="on-risk-rows" aria-label="环境模型逐股概率">
      <thead><tr><th>顺位 / 证券</th><th>原风险顺位</th><th>大跌概率</th><th>大涨概率</th>
        <th>概率差 / 百分点</th><th>同行 / 只</th><th>同行均涨幅</th><th>行业净流入 / 亿元</th>{!live && <th>次日实际</th>}</tr></thead>
      <tbody>{rows.map(({ row: r, estimate: e }) => {
        const peer = r.peer;
        const amount = peer?.netInflow;
        return <tr key={r.code}><th>{e.rank}　{r.name}<small>{r.code}</small></th>
          <td>{r.fixed ? '固定观察' : r.estimates.balanced?.rank ?? '新入选'}</td>
          <td><span className="on-risk-meter" data-change="-1"><i style={{ width: rate(e.down) }} />{rate(e.down)}</span></td>
          <td><span className="on-risk-meter" data-change="1"><i style={{ width: rate(e.up) }} />{rate(e.up)}</span></td>
          <td data-change={Math.sign(e.up - e.down)}>{signed((e.up - e.down) * 100)}</td>
          <td title={peer?.industries.join(' / ')}>{peer ? `${peer.peers} / ${peer.universe}` : '覆盖不足'}</td>
          <td data-change={Math.sign(peer?.mean ?? 0)}>{peer ? percent(peer.mean) : '无可比组'}</td>
          <td data-change={Math.sign(amount ?? 0)}>{amount == null ? peer && peer.industries.length > 1 ? '多行业' : '未取得' : signed(amount / 1e8, 2)}</td>
          {!live && <td data-change={Math.sign(r.return ?? 0)}>{r.return == null ? poolMissing[r.missing ?? ''] ?? '缺少行情' : percent(r.return)}</td>}
        </tr>;
      })}</tbody>
    </table>
  </>;
}

export function EnvironmentReview({ data, study, threshold }: { data: AdaptiveSummary; study: RiskSummary; threshold: string }) {
  const { days, minimumDays, minimumNames } = study;
  const [market, setMarket] = useState('ALL');
  const [date, setDate] = useState('');
  const group = data.groups.find(g => g.regime === market) ?? data.groups[0];
  const available = days.filter(d => d.adaptive && (group.regime === 'ALL' || d.adaptive.regime === group.regime));
  const day = available.find(d => d.day === date) ?? available[0];
  return <>
    <div className="overnight-window-filter" role="group" aria-label="市场强弱">
      {data.groups.map(g => <button type="button" key={g.regime} aria-pressed={group.regime === g.regime}
        onClick={() => { setMarket(g.regime); setDate(''); }}>{regimes[g.regime]} · {g.windows} 日</button>)}
      <span>上涨占比 ≥ 60% 为普涨，≤ 40% 为普跌。{data.incomplete > 0 && `另有 ${data.incomplete} 日缺少部分模型，不计入对照。`}</span>
    </div>
    <GroupResults group={group} />
    {group.windows ? <p>原风险模型为「兼顾大跌」名单。次日涨跌达到 {threshold} 计入对应方向，Brier 误差越低越好。各组与原风险模型比较，去掉差额最大的一天后按日等权。</p>
      : <p>暂无四组模型可同时核验的窗口。{days.length ? '仅按日展示可用的实验。' : '本组尚无有效风险预测。'}
        各层至少需要 {minimumDays} 个训练日，每日至少 {minimumNames} 条。</p>}
    {day?.adaptive && <>
      <div className="on-risk-day"><b>逐股核验</b>
        <select aria-label="环境预测日期" value={day.day} onChange={e => setDate(e.target.value)}>
          {available.map(d => <option value={d.day} key={d.day}>{d.day}</option>)}
        </select>
        <small>目标日 {day.target ?? '日历未覆盖'} · 行情快照 {day.adaptive.marketAt.slice(11, 19)} · 各层训练至少 {minimumDays} 日，每日至少 {minimumNames} 条</small>
      </div>
      <EnvironmentRows day={day} study={day.adaptive} />
    </>}
  </>;
}
