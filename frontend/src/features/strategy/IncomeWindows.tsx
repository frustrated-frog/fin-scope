import { useMemo, useState } from 'react';
import { eras, incomeRules, periods, type Era, type IncomeReport } from './incomeReport';
import { annualSummary, annualWindows, targetExcess, type AnnualWindow, type StartingMode } from './annualWindowReturns';
import { pct, signed, tone } from './longHorizonReport';
import { ParticipationEffects } from './ParticipationEffects';
import type { Participation } from './participationReport';
import './IncomeWindows.css';

type Selection = {
  data: IncomeReport; era: Era; rule: string; switchEra: (key: Era) => void; participation?: Participation;
};
const modes = { carry: '连续持仓', cash: '空仓重启' };

function Bars({ rows, mode, selected, pick }: {
  rows: AnnualWindow[]; mode: StartingMode; selected: number; pick: (v: number) => void;
}) {
  const scale = Math.max(.6, ...rows.map(r => Math.abs(r[mode].excess) * 1.08));
  const level = (v: number) => (50 - 50 * v / scale) + '%';
  return <div className="lh-window-bars" role="group" aria-label="各月起点滚动一年与沪深 300 收益差">
    {[targetExcess, 0, -targetExcess].map(v => <span key={v} style={{ top: level(v) }} aria-hidden="true">
      {signed(v, 0)}</span>)}
    {rows.map((r, i) => {
      const v = r[mode].excess;
      const label = r.start + ' 至 ' + r.end + '，比沪深 300 ' + signed(v) + ' 个百分点';
      return <button key={r.start} type="button" aria-label={label} aria-pressed={i === selected} title={label}
        tabIndex={i === selected ? 0 : -1} onClick={() => pick(i)} onKeyDown={e => {
          if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
            e.preventDefault();
            const next = e.key === 'ArrowLeft' ? e.currentTarget.previousElementSibling : e.currentTarget.nextElementSibling;
            if (next instanceof HTMLButtonElement) {
              pick(i + (e.key === 'ArrowLeft' ? -1 : 1));
              next.focus();
            }
          }
        }}>
        <i className={tone(v)} style={{ top: level(Math.max(v, 0)), height: (50 * Math.abs(v) / scale) + '%' }} />
        {(i === 0 || (r.start.slice(5, 7) === '01' && i > 2)) &&
          <small>{r.start.slice(0, 4)}</small>}
      </button>;
    })}
  </div>;
}

function Detail({ row, mode, fund }: { row: AnnualWindow; mode: StartingMode; fund: string }) {
  return <section className="lh-panel lh-q-table">
    <header><h4>{row.start} 至 {row.end}</h4>
      <div className="lh-window-refs">{([['沪深 300', row.index], ['510300', row.broad], [fund, row.fund]] as const)
        .map(([title, net]) => <span key={title}>{title} <b className={tone(net)}>{pct(net)}</b></span>)}</div></header>
    <table aria-label="选中一年的两种起步方式">
      <thead><tr><th>同一窗口</th><th>扣费收益</th><th>最大回撤</th><th>比沪深 300 / 点</th>
        <th>比 510300 / 点</th><th>比 {fund} / 点</th><th>达到 +50 点</th></tr></thead>
      <tbody>{(['carry', 'cash'] as const).map(k => {
        const x = row[k];
        return <tr key={k} data-active={k === mode}><th scope="row">{modes[k]}</th>
          {[x.net, x.drawdown, x.excess, x.net - row.broad, x.style].map((v, i) =>
            <td key={i} className={tone(v)}>{i < 2 ? pct(v) : signed(v)}</td>)}
          <td>{x.excess >= targetExcess ? '达到' : '未达到'}</td></tr>;
      })}</tbody>
    </table>
    {row.cashPending && <p className="lh-warn">所选一年重启账户有长期缺价、期末无成交或权益待核。</p>}
  </section>;
}

export function IncomeWindows({ data, era, rule, switchEra, participation }: Selection) {
  const [mode, change] = useState<StartingMode>('carry');
  const [start, setStart] = useState('');
  const groups = useMemo(() => eras.map(key => {
    const rows = annualWindows(data.parts[key], rule, periods[key].fund);
    return { key, rows, summary: annualSummary(rows, mode) };
  }), [data, rule, mode]);
  const { rows, summary } = groups[eras.indexOf(era)];
  const at = rows.findIndex(r => r.start === start);
  const selected = at < 0 ? rows.length - 1 : at;
  const result = rows[selected][mode];
  const pick = (v: number) => setStart(rows[v].start);
  const all = groups.reduce((t, g) => t + g.rows.length, 0);
  const hits = groups.reduce((t, g) => t + g.summary.goals, 0);
  const marked = data.parts[era].launches[0].accounts[rule].base.pending;
  return <>
    <section className="lh-panel lh-q-table">
      <header><h4>{incomeRules[rule]} · 滚动 12 个月</h4>
        <span>达到超额 50 个百分点的窗口　{hits} / {all}</span>
        <div className="lh-mode">{(['carry', 'cash'] as const).map(k =>
          <button type="button" key={k} aria-pressed={k === mode} onClick={() => change(k)}>{modes[k]}</button>)}</div>
      </header>
      <table aria-label="三段滚动一年表现">
        <thead><tr><th>区间</th><th>窗口</th><th>胜沪深 300</th><th>胜风格基金</th>
          <th>亏损</th><th>亏损但胜指数</th><th>中位差 / 点</th><th>最低差</th><th>最高差</th><th>达到 +50 点</th></tr></thead>
        <tbody>{groups.map(({ key, summary: s }) => <tr key={key} data-active={key === era}>
          <th scope="row"><button type="button" aria-label={'查看 ' + periods[key].label + ' 滚动一年'}
            aria-pressed={key === era} onClick={() => switchEra(key)}>{periods[key].label}</button></th>
          <td>{s.n}</td><td>{s.wins}</td><td>{s.style} <small>（{periods[key].fund}）</small></td>
          <td>{s.losses}</td><td>{s.relativeOnly}</td>
          {[s.mid, s.minimum, s.maximum].map((x, i) => <td key={i} className={tone(x)}>{signed(x)}</td>)}
          <td>{s.goals} / {s.n}</td></tr>)}</tbody>
      </table>
      <p>按月末计算完整一年，三段独立，窗口重叠。差值为扣费收益减同期沪深 300 价格指数收益。
        {mode === 'carry' ? '连续持仓沿用期初持股和现金。' : '每个起点用原始本金重新选股、下单。'}
        {mode === 'carry' && marked > 0 && <span className="lh-warn"> 本段连续账户有缺价或权益待核。</span>}
        {mode === 'cash' && rows.some(r => r.cashPending) && <span className="lh-warn"> 本段 {rows.filter(r => r.cashPending).length} 个起点待核。</span>}</p>
    </section>
    <section className="lh-panel lh-rolling">
      <header><h4>{modes[mode]} · 各起点比沪深 300 / 百分点</h4>
        <span aria-live="polite">所选一年净收益 <b className={tone(result.net)}>{pct(result.net)}</b>
          {' '}· 比指数 <b className={tone(result.excess)}>{signed(result.excess)}</b> 点</span>
        <div className="lh-mode">
          <button type="button" onClick={() => pick(summary.low)}>最低差</button>
          <button type="button" onClick={() => pick(summary.high)}>最高差</button>
          <button type="button" onClick={() => pick(rows.length - 1)}>最近满一年</button>
          <select aria-label="滚动窗口起点" value={rows[selected].start} onChange={e => setStart(e.target.value)}>
            {rows.map(r => <option key={r.start} value={r.start}>{r.start} 起</option>)}
          </select>
        </div>
      </header>
      <Bars {...{ rows, mode, selected, pick }} />
    </section>
    <Detail row={rows[selected]} mode={mode} fund={periods[era].fund} />
    {rule === 'BALANCED' && participation && <ParticipationEffects
      sample={participation.parts[era].windows[selected][mode]} fund={periods[era].fund}
      title={modes[mode] + '归因 · ' + rows[selected].start + ' 至 ' + rows[selected].end} />}
  </>;
}
