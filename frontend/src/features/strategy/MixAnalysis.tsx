import { useState } from 'react';
import { TerminalSeries } from './TerminalSeries';

type Flows = { carried: number; traded: number; other: number; fees: number; fills: number; expired: number };
type Book = Flows & {
  opening: number; closing: number; net: number; pnl: number; excess: number;
  drawdown: number; peak: string | null; trough: string | null; recovered: string | null;
};
type Slice = Flows & { equity: number; change: number; net: number; drawdown: number };
type Holdings = { code: string; left: number; right: number; leftWeight: number; rightWeight: number };
export type MixDay = {
  day: string; benchmark: number; indexChange: number; overlap: number | null;
  shared: number; total: number; stocks: Holdings[]; left: Slice; right: Slice; combined: Slice;
};
export type MixSummary = {
  base: string; end: string; days: number; benchmark: number; leftWeight: number; reduction: number;
  samePath: boolean; left: Book; right: Book; combined: Book;
  risk: {
    bothDown: number; bothBehind: number; underwater: number; longest: number; jointDepth: number;
    deepest: string | null; invested: number; sharedDays: number;
    meanOverlap: number | null; peakOverlap: number | null; peakDay: string | null;
  };
  dependence: {
    active: number[]; rho: number | null; excessRho: number | null; dailyVol?: number[]; reason?: string;
  };
};

const accounts = ['left', 'right', 'combined'] as const;
type Names = Record<typeof accounts[number], string>;
const colors = { left: 'var(--st-indigo)', right: 'var(--st-warn)', combined: 'var(--st-cyan)' };
const money = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const signed = new Intl.NumberFormat('zh-CN', {
  minimumFractionDigits: 2, maximumFractionDigits: 2, signDisplay: 'exceptZero', useGrouping: false,
});

export function pct(n: number | null) {
  return n == null ? '—' : (n * 100).toFixed(2) + '%';
}

export function rho(n: number | null) {
  return n == null ? '—' : n.toFixed(3);
}

export function delta(n: number, unit: '元' | '%' | '百分点' = '%') {
  const value = signed.format(unit === '元' ? n : 100 * n);
  return <span className={value.startsWith('+') ? 'mx-gain' : value.startsWith('-') ? 'mx-loss' : undefined}>
    {value}{unit === '%' && '%'}
  </span>;
}

function AccountLabel({ id, names }: { id: keyof Names; names: Names }) {
  return <th scope="row"><i style={{ background: colors[id] }} />{names[id]}</th>;
}

function Totals({ data, names }: { data: MixSummary; names: Names }) {
  const { risk, dependence, combined } = data;
  return <>
    <div className="mx-stats">
      <div>日收益相关<b>{rho(dependence.rho)}</b>超额相关 {rho(dependence.excessRho)}</div>
      <div>平均持仓重叠<b>{pct(risk.meanOverlap)}</b>
        {risk.invested ? `同股 ${risk.sharedDays} / ${risk.invested} 日` : '未同时持仓'}</div>
      <div>同跌天数<b>{risk.bothDown} 日</b>同输基准 {risk.bothBehind} 日</div>
      <div title={`共同回撤最深时，双方回撤均达 ${pct(risk.jointDepth)} 或以上`}>
        共同回撤<b>{risk.underwater} 日</b>最长连续 {risk.longest} 日</div>
      <div title="两者中较小的最大回撤减去组合最大回撤，正值说明组合回撤小于两者">
        回撤改善 / 百分点<b>{delta(data.reduction, '百分点')}</b>相对回撤较小一方</div>
    </div>
    {(data.samePath || dependence.reason || dependence.excessRho == null) &&
      <div className="mx-note" role="status">
        {data.samePath && '双方权益、持仓和成交完全相同。'}
        {dependence.reason ? `${dependence.reason}，暂不计算相关性。` :
          dependence.excessRho == null && '一方日超额无波动，无法计算超额相关。'}
        {dependence.reason && `双方持仓或成交 ${dependence.active.join(' / ')} 日。`}
      </div>}
    <div className="mx-table">
      <table aria-label="独立账户与合计表现">
        <thead><tr><th>账户</th><th>期初 / 元</th><th>期末 / 元</th><th>扣费收益</th>
          <th>超额 / 百分点</th><th>日波动</th><th>最大回撤</th><th>成交 / 笔</th><th>税费 / 元</th></tr></thead>
        <tbody>{accounts.map((id, i) => {
          const b = data[id];
          return <tr key={id}>
            <AccountLabel id={id} names={names} />
            <td>{money.format(b.opening)}</td><td>{money.format(b.closing)}</td>
            <td>{delta(b.net)}</td><td>{delta(b.excess, '百分点')}</td><td>{pct(dependence.dailyVol?.[i] ?? null)}</td>
            <td>{delta(-b.drawdown)}</td><td>{b.fills}</td><td>{money.format(b.fees)}</td>
          </tr>;
        })}</tbody>
      </table>
    </div>
    <div className="mx-caption">
      <span>期初占比 {pct(data.leftWeight)} / {pct(1 - data.leftWeight)} · 过窗未成 {combined.expired} 笔</span>
      <span>{combined.trough
        ? `组合峰值 ${combined.peak} → 谷底 ${combined.trough} · ${combined.recovered ? combined.recovered + ' 修复' : '尚未修复'}`
        : '组合区间内无回撤'}</span>
    </div>
  </>;
}

function CloseDetail({ row, names }: { row: MixDay; names: Names }) {
  return <>
    <div className="mx-table">
      <table aria-label="所选日收益核对">
        <thead><tr><th>账户</th><th>日收益</th><th>权益 / 元</th><th>未交易股</th><th>交易股</th>
          <th>其他</th><th>已含税费</th><th>成交 / 未成</th><th>回撤</th></tr></thead>
        <tbody>{accounts.map(id => {
          const b = row[id];
          return <tr key={id}>
            <AccountLabel id={id} names={names} />
            <td>{delta(b.change)}</td><td>{money.format(b.equity)}</td><td>{delta(b.carried, '元')}</td>
            <td>{delta(b.traded, '元')}</td><td>{delta(b.other, '元')}</td><td>{money.format(b.fees)}</td>
            <td>{b.fills} / {b.expired}</td><td>{delta(-b.drawdown)}</td>
          </tr>;
        })}</tbody>
      </table>
    </div>
    <div className="mx-caption">
      <span>沪深 300 当日 {delta(row.indexChange)} · 损益单位为元，交易股含当日持有损益及税费，其他含权益与尾差</span>
      <b>{row.overlap == null ? row.total ? '一方空仓' : '双方空仓' :
        `同股 ${row.shared} / ${row.total} 只 · 重叠 ${pct(row.overlap)}`}</b>
    </div>
    {!!row.total && <div className="mx-table">
      <table aria-label="所选日收盘持仓">
        <thead><tr><th>证券代码</th><th>{names.left} 股数</th><th>权益占比</th>
          <th>{names.right} 股数</th><th>权益占比</th><th>重叠权重</th></tr></thead>
        <tbody>{row.stocks.map(s => <tr key={s.code} data-shared={!!s.left && !!s.right}>
          <th scope="row">{s.code}</th><td>{s.left}</td><td>{pct(s.leftWeight)}</td>
          <td>{s.right}</td><td>{pct(s.rightWeight)}</td><td>{pct(Math.min(s.leftWeight, s.rightWeight))}</td>
        </tr>)}</tbody>
      </table>
    </div>}
  </>;
}

function Events({ rows, selected, select }: { rows: MixDay[]; selected: number; select: (n: number) => void }) {
  // Use the plot's 53..656 range in the TerminalSeries viewBox. Each mark ends at its closing date.
  return <div className="mx-events" aria-hidden="true">
    <div><span>同回撤</span><span>同跌</span><span>同股</span></div>
    <div>{rows.map((r, i) =>
      <div key={r.day} data-picked={selected === i + 1} title={r.day} onClick={() => select(i + 1)}>
        <i data-on={r.left.drawdown > 0 && r.right.drawdown > 0} />
        <i data-on={r.left.change < 0 && r.right.change < 0} />
        <i data-on={r.shared > 0} />
      </div>)}</div>
  </div>;
}

export function MixAnalysis({ data, rows, job, second }: {
  data: MixSummary; rows: MixDay[]; job: number; second: number;
}) {
  const [cursor, select] = useState(rows.length);
  const [drawdown, toggle] = useState(false);
  const names = { left: '#' + job, right: '#' + second, combined: '组合' };
  const labels = [data.base, ...rows.map(r => r.day)];
  const lines = accounts.map(id => ({
    name: names[id], color: colors[id], area: id === 'combined',
    values: [0, ...rows.map(r => drawdown ? -r[id].drawdown : r[id].net)],
  }));
  const jumps = [
    ['组合谷底', data.combined.trough], ['共同回撤最深', data.risk.deepest], ['重叠最高', data.risk.peakDay],
  ] as const;
  return <>
    <Totals data={data} names={names} />
    <section className="mx-plot" aria-label="组合逐日走势">
      <div className="dr-phase" role="group" aria-label="曲线指标">
        <button type="button" aria-pressed={!drawdown} onClick={() => toggle(false)}>收益</button>
        <button type="button" aria-pressed={drawdown} onClick={() => toggle(true)}>回撤</button>
      </div>
      <TerminalSeries labels={labels} lines={drawdown ? lines : [...lines, {
        name: '沪深 300', color: 'var(--st-muted)', dashed: true, values: [0, ...rows.map(r => r.benchmark)],
      }]} selected={cursor} onPick={select} format={n => signed.format(100 * n) + '%'}
        title={drawdown ? '距区间内前高' : '累计扣费收益'} baseline={0} height={132} />
      <Events rows={rows} selected={cursor} select={select} />
    </section>
    <div className="mx-pick">
      <strong>收盘核对</strong>
      <select aria-label="组合估值日" value={cursor} onChange={e => select(Number(e.target.value))}>
        {labels.map((day, i) => <option key={day} value={i}>{day}{i === 0 && ' · 基期'}</option>)}
      </select>
      {jumps.map(([label, day]) => <button key={label} type="button" disabled={!day}
        onClick={() => day && select(labels.indexOf(day))}>{label}</button>)}
    </div>
    {cursor ? <CloseDetail row={rows[cursor - 1]} names={names} /> :
      <div className="mx-caption">基期收盘仅用于计算期初权益，首个共同收益日为 {rows[0].day}。</div>}
  </>;
}
