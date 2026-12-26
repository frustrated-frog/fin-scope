import { useState } from 'react';
import { money, pct, signed, tone, type CashStarts } from './longHorizonReport';
import { stressPairs, type CashStress, type StressGroup } from './qualityGrowthReport';

const labels: Record<StressGroup, string> = {
  positive: '剔除正贡献前三', negative: '剔除负贡献前三', statements: '取消估算门槛',
};
const cases = { base: '25 万元', friction: '双倍摩擦', delay: '延后一日', smaller: '10 万元', larger: '100 万元' };

export function CashStressPanel({ report, original }: { report: CashStress; original: CashStarts }) {
  const [id, choose] = useState('base');
  const [which, select] = useState<StressGroup>('positive');
  const stats = report.summary[which][id];
  function pair(side: StressGroup, start: number) {
    const row = report.launches[start];
    const [left, right] = stressPairs[side];
    const a = row.accounts[left][id];
    const b = (right === 'EP_ONLY' ? original.launches[start] : row).accounts[right][id];
    return { a, b, diff: a.net - b.net };
  }
  const { a, b } = pair(which, 0);
  return <section className="lh-panel lh-q-table">
    <header><h4>现金流筛查 · 配对重跑</h4>
      <select aria-label="现金流重跑条件" value={id} onChange={e => choose(e.target.value)}>
        {Object.entries(cases).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
      </select>
    </header>
    <table aria-label="双边剔除与取消估算要求">
      <thead><tr><th>选中情景</th><th>筛查</th><th>原组合</th><th>全期差</th><th>重启差</th><th>年胜数</th></tr></thead>
      <tbody>{(Object.keys(labels) as StressGroup[]).map(side => {
        const full = pair(side, 0);
        const year = report.summary[side][id];
        return <tr key={side} data-active={side === which}>
          <th scope="row"><button type="button" onClick={() => select(side)} aria-pressed={side === which}>{labels[side]}</button></th>
          {[full.a.net, full.b.net, full.diff, pair(side, 1).diff].map((v, i) =>
            <td key={i} className={tone(v)}>{i < 2 ? pct(v) : signed(v)}</td>)}
          <td>{year.wins} / {year.count}</td>
        </tr>;
      })}</tbody>
    </table>
    <p>{which === 'statements' ?
      <>去掉估算可用性要求，新增 {money(report.more)} 个可判断股月，另排除 {money(report.vetoed)} 个，筛查目标改变 {money(report.changed.STATEMENTS)} 席。</> :
      <>两组同时排除 <code>{report.excluded[which].join('、')}</code>，重新选股、调仓、计费。
        筛查和原组合分别改变 {report.changed[stressPairs[which][0]]}、{report.changed[stressPairs[which][1]]} 个目标席次。
        名单来自全期损益，仅作压力检查。</>}</p>
    <p>全期最大回撤依次为 <b className={tone(a.drawdown)}>{pct(a.drawdown)}</b> 与 <b className={tone(b.drawdown)}>{pct(b.drawdown)}</b>。
      {stats.count} 个重叠年度起点中分别有 {stats.losses}、{stats.peerLosses} 个亏损。
      {stats.pending > 0 && <span className="lh-warn">{stats.pending} 对账户待核。</span>}</p>
    <p>两列差为百分点，重启日 {report.launches[1].start}。共核对 {money(report.checks.accounts)} 套压力账户 · <code>{report.digest.slice(0, 12)}</code></p>
  </section>;
}
