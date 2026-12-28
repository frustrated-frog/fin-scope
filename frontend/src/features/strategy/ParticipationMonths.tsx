import { useState } from 'react';
import { ParticipationEffects } from './ParticipationEffects';
import { pct, signed, tone } from './longHorizonReport';
import { rules, stateOf, states, type Month, type ParticipationPart, type State } from './participationReport';

type Props = { part: ParticipationPart; fund: string; start: string; end: string };
const gap = (v: Month) => v.nets.ADAPT - v.nets.BALANCED;

function worst(rows: Month[]) {
  return rows.reduce((a, b) => gap(a) <= gap(b) ? a : b);
}

function Timeline({ rows, selected, choose }: { rows: Month[]; selected: Month; choose: (m: Month) => void }) {
  const scale = Math.max(.0001, ...rows.map(r => Math.abs(gap(r))));
  return <div className="lh-month-ribbon" role="group" aria-label="按月份查看换股减仓相对原组的收益差">
    {rows.map((r, i) => {
      const value = gap(r);
      const height = Math.abs(value) / scale * 46;
      const label = r.end.slice(0, 7) + ' ' + states[stateOf(r)] + ' ' + signed(value) + ' 个百分点';
      return <button type="button" key={r.end} title={label} aria-label={label}
        aria-pressed={selected === r} data-matched={stateOf(selected) === stateOf(r)}
        onClick={() => choose(r)} tabIndex={selected === r ? 0 : -1} onKeyDown={e => {
          if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') {
            return;
          }
          e.preventDefault();
          const next = i + (e.key === 'ArrowLeft' ? -1 : 1);
          if (rows[next]) {
            choose(rows[next]);
            const node = e.currentTarget.parentElement?.children[next];
            if (node instanceof HTMLButtonElement) {
              node.focus();
            }
          }
        }}>
        <i className={tone(value)} style={{ height: height + '%', top: (value > 0 ? 50 - height : 50) + '%' }} />
        {(i === 0 || (r.end.slice(5, 7) === '01' && i > 3 && i < rows.length - 3)) &&
          <small>{r.end.slice(0, 4)}</small>}
      </button>;
    })}
  </div>;
}

function Matrix({ part, selected, choose }: {
  part: ParticipationPart; selected: State; choose: (state: State) => void;
}) {
  const { linked, regimes } = part;
  const delta = linked.candidate - linked.original;
  return <section className="lh-panel lh-state-matrix">
    <header><h4>月末判断 × 次月涨跌</h4><span>对累计差的贡献 / 百分点</span></header>
    <table aria-label="行情判断对完整月份累计收益差的贡献">
      <thead><tr><th>近 60 日</th><th>次月上涨</th><th>次月未涨</th></tr></thead>
      <tbody>{(['strong', 'weak'] as const).map(strength => <tr key={strength}>
        <th scope="row">{strength === 'strong' ? '偏强' : '偏弱'}<small>{strength === 'strong' ? '≥ 0%' : '< 0%'}</small></th>
        {(['Up', 'Down'] as const).map(sign => {
          const key: State = `${strength}${sign}`;
          const n = regimes[key].count;
          const value = linked.effects[key];
          return <td key={sign}><button type="button" disabled={!n} aria-pressed={selected === key}
            aria-label={states[key] + ' ' + n + ' 个月'} onClick={() => choose(key)}>
            <strong className={tone(value)}>{n ? signed(value) : '无样本'}</strong><small>{n} 个月</small>
          </button></td>;
        })}
      </tr>)}</tbody>
    </table>
    <div className="lh-line"><span>完整月份累计差</span><b className={tone(delta)}>{signed(delta)} 个百分点</b></div>
    <p>{linked.start} 至 {linked.end}，按复利拆分换股减仓相对原组的差额。点击分类定位到该类拖累最大的月份。</p>
  </section>;
}

export function ParticipationMonths({ part, fund, start, end }: Props) {
  const [date, setDate] = useState('');
  const [all, setAll] = useState(false);
  const months = part.months;
  const row = months.find(m => m.end === date) ?? worst(months);
  const key = stateOf(row);
  const group = part.regimes[key];
  const rising = months.filter(m => m.nets['000300'] > 0);
  const lag = rising.filter(m => m.nets.BALANCED < m.nets['000300']);
  const together = lag.filter(m => m.nets[fund] < m.nets['510300']);
  const wins = months.filter(m => m.nets['000300'] <= 0 && m.nets.BALANCED > m.nets['000300']);
  const select = (r: Month) => {
    setDate(r.end);
    setAll(false);
  };
  const focus = ['BALANCED', 'ADAPT'];
  const selected = all ? {
    nets: { ...part.references, ...Object.fromEntries(focus.map(k => [k, part.full[k].base.net])) },
    effects: Object.fromEntries(focus.map(k => [k, part.effects[k].effects])),
  } : row;
  return <>
    <div className="lh-participation-pair">
      <Matrix part={part} selected={key} choose={v => select(worst(months.filter(m => stateOf(m) === v)))} />
      <section className="lh-panel lh-q-table lh-month-detail">
        <header><h4>{states[key]} · {group.count} 个月</h4>
          <div className="lh-mode">
            <button type="button" onClick={() => select(worst(months))}>最大拖累月</button>
            <select aria-label="查看完整月份" value={row.end} onChange={e => {
              setDate(e.target.value);
              setAll(false);
            }}>
              {months.map(m => <option value={m.end} key={m.end}>{m.end.slice(0, 7)} · {states[stateOf(m)]}</option>)}
            </select>
          </div>
        </header>
        <Timeline rows={months} choose={select} selected={row} />
        <table aria-label="选中月份与同类月份的平均表现">
          <thead><tr><th>当月净收益</th>{[...focus, '000300', fund].map(k =>
            <th key={k}>{rules[k] ?? (k === '000300' ? '沪深 300' : k)}</th>)}<th>比原组 / 点</th></tr></thead>
          <tbody>{[row.nets, group.means].map((nets, i) => <tr key={i}>
            <th scope="row">{i ? '同类月均' : row.end.slice(0, 7)}</th>
            {[...focus, '000300', fund].map(k => <td className={tone(nets[k])} key={k}>{pct(nets[k])}</td>)}
            <td className={tone(nets.ADAPT - nets.BALANCED)}>{signed(nets.ADAPT - nets.BALANCED)}</td>
          </tr>)}</tbody>
        </table>
        <p>上月末沪深 300 近 60 日 <b className={tone(row.market60)}>{pct(row.market60)}</b>。
          柱高是当月相对原组的收益差，亮柱属于所选分类。次月涨跌只用于复盘。</p>
      </section>
    </div>
    <ParticipationEffects sample={selected} title={all ? start + ' 至 ' + end : row.start + ' 至 ' + row.end}
      fund={fund} controls={<div className="lh-mode">
        <button type="button" aria-pressed={!all} onClick={() => setAll(false)}>所选月归因</button>
        <button type="button" aria-pressed={all} onClick={() => setAll(true)}>全期归因</button>
      </div>} />
    <section className="lh-panel lh-style-note" aria-label="上涨月与红利风格对照">
      <strong>风格对照</strong>
      <span>沪深 300 上涨的 {rising.length} 个月，原组有 <b>{lag.length}</b> 个月落后指数，
        其中 <b>{together.length}</b> 个月 {fund} 也落后 510300。</span>
      <span>指数未涨的 {months.length - rising.length} 个月，原组 <b>{wins.length}</b> 次跑赢指数。</span>
    </section>
  </>;
}
