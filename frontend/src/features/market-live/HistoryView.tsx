import { useState } from 'react';
import { signed, useAnalysis, type Context } from './analysis';
import { cash, pct, sign, typeOf } from './live';

type Measure = { value: number; count: number; percentile: number | null };
type Reading = { code: string; move: Measure; rank: Measure | null; amount: Measure | null; streak: Measure | null };
type History = { days: number; minimum: number; benchmark: number | null; rows: Reading[] };
const metrics = { move: '区间涨跌', amount: '区间成交', rank: '名次前移', streak: '连续同向' };
type Metric = keyof typeof metrics;
const columns = Object.keys(metrics) as Metric[];

function Cell({ measure, metric }: { measure: Measure | null; metric: Metric }) {
  if (!measure) {
    return <td>—</td>;
  }
  const { value, count, percentile } = measure;
  const format = metric === 'move' ? pct(value) : metric === 'amount' ? cash(value) :
    signed(value) + (metric === 'rank' ? ' 位' : ' 分');
  return <td>
    <span className={metric === 'amount' ? '' : sign(value)}>{format}</span>
    <span className={'ml-percentile ' + (percentile != null && percentile >= 95 ? 'ml-warn' : '')}>
      {percentile == null ? '—' : 'P' + percentile.toFixed(1)} · {count}日
    </span>
  </td>;
}

export function HistoryView(props: Context) {
  const [sameSide, setSameSide] = useState(false);
  const [sort, setSort] = useState<Metric>('move');
  const [scope, setScope] = useState('行业');
  const { panel, open } = props;
  const { value, pending } = useAnalysis<History>(props, 'history', '&sameSide=' + sameSide);
  const names = new Map(panel.rows.map(r => [r.code, r.name]));
  const rows = value?.rows.filter(r => typeOf(r.code) === scope).sort((a, b) =>
    (b[sort]?.percentile ?? -1) - (a[sort]?.percentile ?? -1) ||
    Math.abs(b[sort]?.value ?? 0) - Math.abs(a[sort]?.value ?? 0) || a.code.localeCompare(b.code));
  return <section className="ml-table ml-analysis">
    <header><h3>历史同刻比较</h3><small>{panel.asOf} · {panel.span} 分钟</small>
      <nav aria-label="历史比较范围">{['行业', '自选', '指数'].map(s =>
        <button key={s} aria-pressed={scope === s} onClick={() => { setScope(s); setSort('move'); }}>{s}</button>)}</nav>
      <nav aria-label="对照交易日">
        <button aria-pressed={!sameSide} onClick={() => setSameSide(false)}>全部交易日</button>
        <button aria-pressed={sameSide} onClick={() => setSameSide(true)}>沪深 300 同方向</button>
      </nav>
    </header>
    {!value ? pending : <>
      <p className="ml-quiet">已归档 {value.days} / 30 日　·　每项至少 {value.minimum} 个有效样本才显示分位
        {sameSide && (value.benchmark == null ? '　·　缺少基准，暂停对照' : '　·　本期基准 ' + pct(value.benchmark))}
        {value.days < value.minimum && '　·　正在积累历史，暂按当前数值的绝对值排序'}</p>
      <div className="ml-scroll" key={scope + sort}>
        <table aria-label="分钟历史分位"><thead><tr><th>名称</th>
          {columns.map(k => <th key={k}><button disabled={k === 'rank' && scope !== '行业'} aria-pressed={sort === k}
            onClick={() => setSort(k)}>{metrics[k]} {sort === k && '↓'}<span className="ml-percentile">分位 · 样本</span></button></th>)}
        </tr></thead><tbody>{rows?.map(r => <tr key={r.code} onClick={() => open(r.code)}>
          <th><button>{names.get(r.code) || r.code}</button></th>
          {columns.map(k => <Cell key={k} measure={r[k]} metric={k} />)}
        </tr>)}</tbody></table>
        {!rows?.length && <p className="ml-empty">当前时点缺少完整的 {panel.span} 分钟区间。</p>}
      </div>
      <footer>对比同标的同一时刻，按绝对值排序，平值计半。P95 以上高亮。名次为日涨幅排名，正数表示前移。连续分钟数以正负区分涨跌，平盘或午休中断。</footer>
    </>}
  </section>;
}
