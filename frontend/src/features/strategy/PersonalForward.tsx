import { useState } from 'react';
import { CostDecisions, CostEffect } from './PersonalCosts';
import { TerminalSeries } from './TerminalSeries';
import { cash, rate, signed, type Assessment, type ForwardExperiment, type Snapshot } from './personalResearchTypes';

const money = (n: number) => (n > 0 ? '+' : '') + cash(n);
const color = (n: number) => !n ? '' : n > 0 ? 'positive' : 'negative';

function Returns({ effect, row }: { effect: ForwardExperiment; row: Assessment }) {
  const { series } = effect;
  const [cursor, select] = useState(series.length - 1);
  return <TerminalSeries labels={series.map(d => d[0])} selected={cursor} onPick={select}
    title="前向模拟 · 收盘扣费收益" format={signed} baseline={0} height={158}
    lines={[
      {name: '实验 P' + row.id, color: 'var(--st-cyan)', values: series.map(d => d[1]), area: true},
      {name: '原规则 P' + row.peer, color: 'var(--st-indigo)', values: series.map(d => d[2])},
      {name: '沪深 300', color: 'var(--st-muted)', values: series.map(d => d[3]), dashed: true},
    ]} />;
}

export function ForwardPair({ data, row }: {data: Snapshot; row: Assessment}) {
  const pair = [row.id, row.peer].map(id => data.accounts.find(a => a.id === id));
  const [main, peer] = pair;
  const effect = row.experiment;
  if (!main || !peer || !main.costTrial) {
    return <p role="alert">缺少同画像的配对账户，暂不比较。</p>;
  }
  const symbols = Array.from(new Set(pair.flatMap(a => [
    ...Object.keys(a?.crossTargets ?? {}), ...Object.keys(a?.positions ?? {}),
  ]))).sort();
  return <>
    <div className="pr-line pr-preview">
      <strong>实验 P{row.id} · 原规则 P{row.peer}</strong>
      <span>各 {cash(main.capital)} 元 · {row.firstDay} 起 · 沪深 300</span>
      <small>小额调仓门槛 · 预计佣金占成交额 ≥ {rate(main.costTrial.threshold)}</small>
    </div>
    {effect && row.main && row.control && <>
      <CostEffect result={effect} forward />
      <Returns key={row.end} effect={effect} row={row} />
      <div className="pr-line">
        <span>期初权益差 {money(effect.openingGap)} 元</span>
        <span>期末权益差 {money(effect.endingGap)} 元</span>
        <span>收盘持仓不同 {effect.different} 日</span>
        <span>再次触发 {effect.repeated} 次</span>
      </div>
      <div className="pr-scroll"><table aria-label="配对收盘表现">
        <thead><tr><th>账户</th><th>扣费盈亏 / 元</th><th>扣费收益</th><th>最大回撤</th>
          <th>平均仓位</th><th>平均开盘偏离</th><th>税费 / 元</th></tr></thead>
        <tbody>{[row.main, row.control].map((m, i) => <tr key={i}>
          <th>{i ? '原规则 P' + row.peer : '实验 P' + row.id}</th>
          <td className={color(m.pnl)}>{money(m.pnl)}</td><td className={color(m.net)}>{signed(m.net)}</td>
          <td>{signed(-m.drawdown)}</td><td>{rate(m.exposure ?? null)}</td>
          <td>{m.deviation == null ? '无撮合记录' : rate(m.deviation)}</td><td>{cash(m.fees)}</td>
        </tr>)}</tbody>
      </table></div>
    </>}
    <div className="pr-line pr-verdict"><strong>{row.days} / {data.validation?.window} 个收盘日</strong>
      <span>{row.reason}</span><small>仅作配对观察，不参与组合筛选。</small>
    </div>
    <h4>账户与开盘计划</h4>
    {[main, peer].map(a => <div className="pr-line" key={a.id}>
      <strong>P{a.id}</strong><span>现金 {cash(a.cash)} 元</span><span>累计成交 {a.fills} 笔</span>
      <span>{a.crossPlan ? a.crossPlan.day + (a.crossPlan.consumed ? ' 已处理' : ' 开盘') : a.status}</span>
      <small>{a.crossPlan ? a.crossPlan.asOf + ' 收盘决策 · ' + a.crossPlan.frozen.slice(11,19) + ' 冻结' : '等待冻结'}</small>
    </div>)}
    {symbols.length > 0 ? <div className="pr-scroll"><table aria-label="配对开盘目标">
      <thead><tr><th>证券</th><th>实验实持 / 股</th><th>原规则实持 / 股</th><th>实验目标</th><th>原规则目标</th></tr></thead>
      <tbody>{symbols.map(c => <tr key={c}>
        <th>{data.stockNames[c]} {c}</th><td>{main.positions[c] ?? 0}</td><td>{peer.positions[c] ?? 0}</td>
        {[main, peer].map(a => <td key={a.id}>{a.crossPlan ? rate(a.crossTargets?.[c] ?? 0) : '未冻结'}</td>)}
      </tr>)}</tbody>
    </table></div> : <p>当前两边均空仓，尚无目标持仓。</p>}
    <p>两边使用相同的收盘数据，按各自持仓生成目标。仅按新增首根五分钟行情撮合，收盘核验后计入比较。</p>
  </>;
}

export function ForwardDetail({ effect, data }: {effect: ForwardExperiment; data: Snapshot}) {
  const gains = effect.stocks.reduce((sum, s) => sum + Math.max(0, s.amount), 0);
  const losses = effect.stocks.reduce((sum, s) => sum + Math.min(0, s.amount), 0);
  return <>
    <section className="pr-box" aria-label="持仓盈亏差异">
      <div className="pr-line"><strong>逐股扣费前盈亏差 · 元</strong>
        <span>相对多赚或少亏 <b className={color(gains)}>{money(gains)}</b></span>
        <span>相对少赚或多亏 <b className={color(losses)}>{money(losses)}</b></span>
        <small>实验减原规则，按市值变动和实际买卖金额计算，包含后续持仓差异。</small>
      </div>
      <div className="pr-line">
        {effect.stocks.map(s => <span key={s.code}>{data.stockNames[s.code]} {s.code} <b className={color(s.amount)}>{money(s.amount)}</b></span>)}
        {!effect.stocks.length && <span>本期逐股盈亏没有差异</span>}
        <small>应收变动差 {money(effect.receivable)} 元 · 未归因 {money(effect.residual)} 元</small>
      </div>
    </section>
    <CostDecisions result={effect} names={data.stockNames} />
  </>;
}
