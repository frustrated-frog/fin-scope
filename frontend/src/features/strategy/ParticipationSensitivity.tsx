import { useMemo, useState } from 'react';
import { pct, signed, tone } from './longHorizonReport';
import { rules, type Month } from './participationReport';
import { omissions, sensitivity, type Omission } from './omittedPeriodReturns';
import { ParticipationRibbon } from './ParticipationRibbon';

const name = (key: string) => rules[key] ?? (key === '000300' ? '沪深 300' : key);
const pair = (left: string, right: string) => name(left) + ' 比 ' + name(right);

export function ParticipationSensitivity({ months, fund }: { months: Month[]; fund: string }) {
  const [kind, setKind] = useState<Omission>('rolling');
  const [index, setIndex] = useState(0);
  const [date, setDate] = useState('');
  const results = useMemo(() => [
    ['BALANCED', fund], ['BALANCED', '510300'], ['BALANCED', '000300'], ['ADAPT', 'BALANCED'],
  ].map(([left, right]) => sensitivity(months, kind, left, right)).filter(r => r !== null), [months, kind, fund]);
  const selected = results[index];
  if (!selected) {
    return <section className="lh-panel"><p>完整月份不足，剔除后没有可比较的月份。</p></section>;
  }
  const { left, right, cuts, low, high, full } = selected;
  const current = cuts.find(r => r.first === date) ?? (full.gap < 0 ? high : low);
  const bars = cuts.map(({ first, label, retained }) => ({
    date: first, value: retained.gap, label: '剔除 ' + label + ' 后相差 ' + signed(retained.gap) + ' 个百分点',
  }));
  const details = [full, current.omitted, current.retained];
  return <>
    <section className="lh-panel lh-q-table lh-part-table">
      <header><h4>依次剔除一段，再比较剩余月份 · 累计收益差 / 百分点</h4><div className="lh-mode">
        {(Object.keys(omissions) as Omission[]).map(k =>
          <button type="button" key={k} aria-pressed={kind === k} onClick={() => {
            setKind(k);
            setDate('');
          }}>{omissions[k]}</button>)}
      </div></header>
      <table aria-label="收益差对剔除时段的敏感性">
        <thead><tr><th>标准账 · 连续持仓</th><th>未剔除</th><th>剔除后领先</th>
          <th>最小差</th><th>对应剔除时间</th><th>最大差</th><th>对应剔除时间</th></tr></thead>
        <tbody>{results.map((r, i) => <tr key={r.right} data-active={i === index}>
          <th scope="row"><button type="button" aria-pressed={i === index} onClick={() => {
            setIndex(i);
            setDate('');
          }}>{pair(r.left, r.right)}</button></th>
          <td className={tone(r.full.gap)}>{signed(r.full.gap)}</td><td>{r.wins} / {r.cuts.length}</td>
          <td className={tone(r.low.retained.gap)}>{signed(r.low.retained.gap)}</td><td>{r.low.label}</td>
          <td className={tone(r.high.retained.gap)}>{signed(r.high.retained.gap)}</td><td>{r.high.label}</td>
        </tr>)}</tbody>
      </table>
      <p>仅用 {months[0].start} 至 {months[months.length - 1].end} 的 {months.length} 个完整月。
        自然年按本段实际覆盖月份剔除。切换对照时优先查看最可能改变原结论的时段。</p>
    </section>
    <div className="lh-pair lh-omission">
      <section className="lh-panel lh-q-table lh-month-detail">
        <header><h4>{pair(left, right)}</h4><div className="lh-mode">
          <button type="button" onClick={() => setDate(low.first)}>最小差</button>
          <button type="button" onClick={() => setDate(high.first)}>最大差</button>
          <select aria-label="选择剔除时段" value={current.first} onChange={e => setDate(e.target.value)}>
            {cuts.map(r => <option key={r.first} value={r.first}>{r.label}</option>)}
          </select>
        </div></header>
        <ParticipationRibbon label="剔除各时段后的累计差" bars={bars} selected={cuts.indexOf(current)}
          choose={i => setDate(cuts[i].first)} />
        <p>每根柱对应一次剔除，横轴按剔除起点排列。柱高为剩余月份的累计收益差，正值表示左侧规则领先。</p>
      </section>
      <section className="lh-panel lh-q-table lh-part-table">
        <header><h4>剔除 {current.label}</h4>
          <span className="lh-warn">{full.gap * current.retained.gap < 0 ? '领先关系反转' : ''}</span></header>
        <table aria-label="剔除前后两边各自的累计净收益">
          <thead><tr><th>计入月份</th><th>月数</th><th>{name(left)}</th><th>{name(right)}</th><th>差 / 点</th></tr></thead>
          <tbody>{details.map((r, i) => <tr key={i} data-main={i === 2}>
            <th scope="row">{['全部', '仅剔除段', '剩余'][i]}</th><td>{r.count}</td>
            <td className={tone(r.left)}>{pct(r.left)}</td><td className={tone(r.right)}>{pct(r.right)}</td>
            <td className={tone(r.gap)}>{signed(r.gap)}</td>
          </tr>)}</tbody>
        </table>
        <p>两边各自连乘再相减。沿用原有仓位和成交路径，未重新下单。各次剔除高度重叠，次数仅用于事后诊断。</p>
      </section>
    </div>
  </>;
}
