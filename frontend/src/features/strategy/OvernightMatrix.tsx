import { useId, useState } from 'react';
import { isBaselineDirection } from './overnightDirectionPresentation';
import { horizonLabels, percent } from './OvernightHorizons';
import type { ExitHorizon, OvernightMode, OvernightReport } from './overnightTypes';

const times = Object.keys(horizonLabels) as ExitHorizon[];
const net = (item: OvernightReport, t: ExitHorizon) => item.outcome?.targets?.find(row => row.target === t)?.actualNetReturn;
const basis = (item: OvernightReport) => item.closeDirection?.target === 'NEXT_SESSION_CLOSE_VS_DECISION_PRICE'
  && !isBaselineDirection(item.closeDirection) ? item.closeDirection.upProbability : undefined;
const probability = (n?: number) => n == null ? '—' : `${(n * 100).toFixed(1)}%`;

function ReturnProfile({ record, average, counts }: {
  record: OvernightReport; average: Array<number | undefined>; counts: number[];
}) {
  const fill = useId();
  const series = times.map(t => net(record, t));
  const values = [...series, ...average].filter((x): x is number => x != null);
  const step = Math.max(.0025, Math.ceil((Math.max(0, ...values) - Math.min(0, ...values)) * 100) / 400);
  const top = Math.max(1, Math.ceil(Math.max(...values) / step));
  const bottom = Math.min(-1, Math.floor(Math.min(...values) / step));
  const x = (i: number) => 63 + i * 101;
  const y = (v: number) => 18 + (top - v / step) * 144 / (top - bottom);
  const points = (data: Array<number | undefined>) => data.map((v, i) => v == null ? '' :
    `${i && data[i - 1] != null ? 'L' : 'M'}${x(i)},${y(v)}`).join(' ');
  return <>
    <div className="on-legend"><span>所选股票</span><span>同批均值</span><small>扣费收益 / %</small></div>
    <svg className="on-profile" viewBox="0 0 407 197" role="img" aria-label={times.map((t, i) =>
      `${horizonLabels[t]} ${percent(series[i])}，同批均值 ${percent(average[i])}`).join('。')}>
      <defs><linearGradient id={fill} x2="0" y2="1"><stop stopColor="currentColor" stopOpacity=".23"/><stop offset="1" stopColor="currentColor" stopOpacity=".01"/></linearGradient></defs>
      {Array.from({ length: top - bottom + 1 }, (_, i) => top - i).map(n =>
        <g key={n}><path d={`M51 ${y(n * step)}H392`} className={n ? 'on-grid' : 'on-zero'} />
          <text x="44" y={y(n * step) + 4} textAnchor="end">{(n * step * 100).toFixed(2)}</text></g>)}
      {times.map((t, i) => <g key={t}><path className="on-grid" d={`M${x(i)} 18V162`}/>
        <text textAnchor="middle" x={x(i)} y="185">{horizonLabels[t]}</text></g>)}
      {series.every(v => v != null) && <path d={`${points(series)} L${x(3)} 162 H${x(0)} Z`} fill={`url(#${fill})`}/>}
      {[average, series].map((line, index) => <g key={index} className={index ? 'on-stock' : 'on-average'}>
        <path d={points(line)} fill="none" stroke="currentColor" strokeWidth={index ? 2.6 : 1.8} strokeDasharray={index ? undefined : '5 4'}/>
        {line.map((v, i) => v == null ? null : <circle key={i} cx={x(i)} cy={y(v)} r={index ? 4 : 2.8}
          stroke="currentColor" strokeWidth="2" fill="var(--surface)"><title>{percent(v)}</title></circle>)}
      </g>)}
    </svg>
    <div className="on-spreads">{times.map((t, i) => {
      const a = average[i], v = series[i];
      const diff = a != null && v != null ? (v - a) * 100 : null;
      return <div key={t}><small>{horizonLabels[t]}</small><b data-change={Math.sign(diff ?? 0)}>{diff == null ? '—' : `${diff > 0 ? '+' : ''}${diff.toFixed(2)}`}</b></div>;
    })}</div>
    <small>相对同批均值 · 百分点　各时点样本 {counts.join(' / ')}</small>
  </>;
}

export function OvernightMatrix({ records, mode, onOpen, names }: {
  records: OvernightReport[]; mode: OvernightMode; onOpen: (report: OvernightReport) => void; names: Map<string, string>;
}) {
  const [cutoff, setCutoff] = useState('');
  const [code, setCode] = useState('');
  const [sort, setSort] = useState<ExitHorizon>();
  const [ascending, setAscending] = useState(false);
  const eligible = records.filter(r => r.mode === mode && r.evidenceKind === 'FORWARD'
    && r.jointResearch?.cohort === 'AUTOMATIC' && r.targetDate
    && (r.outcome?.status === 'SETTLED' || r.outcome?.status === 'PARTIAL') && times.some(t => net(r, t) != null));
  const day = eligible.map(r => r.signalDate).sort().reverse()[0];
  const slots = [...new Set(eligible.filter(r => r.signalDate === day).map(r => r.cutoff))].sort();
  const slot = slots.includes(cutoff) ? cutoff : slots[slots.length - 1];
  const anchor = eligible.find(r => r.signalDate === day && r.cutoff === slot);
  if (!anchor) {
    return null;
  }
  const matching = eligible.filter(r => r.signalDate === day && r.cutoff === slot && r.costBps === anchor.costBps && r.targetDate === anchor.targetDate);
  const group = matching.filter((r, i) => matching.findIndex(item => item.instrumentCode === r.instrumentCode) === i);
  const cohorts = times.map(t => group.map(r => net(r, t)).filter((x): x is number => x != null));
  const average = cohorts.map(values => values.length ? values.reduce((a, b) => a + b, 0) / values.length : undefined);
  const ordered = [...group].sort((a, b) => {
    const left = sort ? net(a, sort) : basis(a);
    const right = sort ? net(b, sort) : basis(b);
    if (left == null || right == null) {
      return Number(left == null) - Number(right == null);
    }
    return ascending ? left - right : right - left;
  });
  const stockName = (instrument: string) => {
    const name = names.get(instrument);
    return name && !instrument.startsWith(name) ? name : undefined;
  };
  const selected = ordered.find(r => r.instrumentCode === code) ?? ordered[0];
  const price = selected.closeDirection?.referencePrice ?? selected.referencePrice;
  const actual = selected.outcome?.closeDirection;
  const change = actual?.status === 'SETTLED' && selected.closeDirection?.target === 'NEXT_SESSION_CLOSE_VS_DECISION_PRICE'
    ? actual.actualReturn : undefined;
  const selectSort = (next?: ExitHorizon) => {
    setAscending(next === sort && !ascending);
    setSort(next);
  };
  return <section className="on-archive" aria-label="最近已结算窗口">
    <header><h4>最近结算<span>历史档案</span></h4><span>{day} → {anchor.targetDate}</span>
      {slots.length === 1 ? <span>判断时点 {slot}</span> : <div role="group" aria-label="档案窗口">{slots.map(t => <button type="button" key={t} aria-pressed={t === slot}
        onClick={() => { setCutoff(t); setCode(''); }}>{t}</button>)}</div>}
      <small>自动{mode === 'TAIL_ENTRY' ? '扫描' : '持仓'} · {group.length} 只 · 成本 {anchor.costBps} bp</small>
    </header>
    <div className="on-split">
      <div className="on-matrix">
        <div className="on-matrix-title"><b>次日扣费收益</b><small>点击表头排序 · 选择证券对照</small></div>
        <div className="on-scroll" key={slot}><table aria-label="同批次日扣费收益"><thead><tr><th>证券</th>
          {[undefined, ...times].map(t => <th key={t ?? 'up'} aria-sort={t === sort ? ascending ? 'ascending' : 'descending' : 'none'}>
            <button type="button" onClick={() => selectSort(t)}>{t ? horizonLabels[t] : '上涨概率'}{sort === t ? ascending ? ' ↑' : ' ↓' : ''}</button></th>)}</tr></thead>
          <tbody>{ordered.map(r => <tr key={r.instrumentCode} data-current={r === selected} onClick={() => setCode(r.instrumentCode)}>
            <th scope="row"><button type="button" aria-pressed={r === selected}>{stockName(r.instrumentCode) && <strong>{stockName(r.instrumentCode)}</strong>}{r.instrumentCode}</button></th>
            <td title={basis(r) == null ? '无同口径模型概率，历史上涨比例不参与排序' : undefined}>{probability(basis(r))}</td>
            {times.map(t => {
              const value = net(r, t);
              return <td key={t} data-change={Math.sign(value ?? 0)} title={value == null ? '未结算或成交条件未核验' : undefined}>
                {value != null && <i style={{ opacity: Math.min(.32, .045 + Math.abs(value) * 4) }}/>}<span>{percent(value)}</span></td>;
            })}</tr>)}</tbody>
          <tfoot><tr><th scope="row" colSpan={2}>同批均值</th>{average.map((v, i) =>
            <td key={times[i]} data-change={Math.sign(v ?? 0)}>{percent(v)}</td>)}</tr></tfoot>
        </table></div>
        <footer>最近 50 份档案中同一决策窗口的样本 · 价格代理 · 缺失项不计均值</footer>
      </div>
      <aside className="on-inspector">
        <header><b>{stockName(selected.instrumentCode)} {selected.instrumentCode}</b><button type="button" onClick={() => onOpen(selected)}>完整研判 ↗</button></header>
        <div className="on-statline"><div><small>决策参考价</small><b>{price != null ? '¥' + price.toFixed(2) : '—'}</b></div>
          <div><small>收盘上涨概率</small><b>{probability(basis(selected))}</b></div>
          <div><small>次日收盘涨跌</small><b data-change={Math.sign(change ?? 0)}>{percent(change)}</b></div></div>
        <ReturnProfile record={selected} average={average} counts={cohorts.map(values => values.length)} />
      </aside>
    </div>
  </section>;
}
