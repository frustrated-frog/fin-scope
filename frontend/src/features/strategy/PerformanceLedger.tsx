import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import './PerformanceLedger.css';

type Value = number | null;
type Source = 'HISTORY' | 'FORWARD';
interface Contribution {
  code: string; net: number; fees: number; openingValue: number; closingValue: number; stale: boolean;
}
interface Interval {
  start: string; end: string; daily: boolean; opening: number; closing: number;
  net: number; market: Value; marketClosing: Value; gap: Value; fees: Value; fills: Value; cash: Value;
  stocks: Contribution[] | null; rights: Value; residual: Value;
}
interface Ready {
  state: 'READY'; start: string; end: string; dates: string[]; opening: number; closing: number;
  net: number; market: Value; marketOpening: Value; gap: Value; maxDrawdown: number; fees: Value; covered: number;
  rows: Interval[]; names: Record<string, string>;
}
type Report = Ready | { state: 'INSUFFICIENT_CLOSES'; dates: string[] };
const format = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const amount = (n: Value, sign = false) => n === null ? '—' : (sign && n > 0 ? '+' : '') + format.format(n);
const rate = (n: Value, base: number) => n === null ? '—' : (n * 100 / base).toFixed(2) + '%';

function EquityChart({ r, selected }: { r: Ready; selected: Interval }) {
  const points = [{ day: r.start, account: r.opening, index: r.marketOpening },
    ...r.rows.map(v => ({ day: v.end, account: v.closing, index: v.marketClosing }))];
  const numbers = points.flatMap(p => p.index === null ? [p.account] : [p.account, p.index]);
  const low = Math.min(...numbers), high = Math.max(...numbers);
  const x = (i: number) => 68 + 600 * i / (points.length - 1);
  const y = (v: number) => high === low ? 64 : 110 - 90 * (v - low) / (high - low);
  function path(key: 'account' | 'index') {
    let previous = false, line = '';
    for (const [i, p] of points.entries()) {
      const value = p[key];
      if (value !== null) {
        line += (previous ? 'L' : 'M') + x(i).toFixed(2) + ' ' + y(value).toFixed(2) + ' ';
      }
      previous = value !== null;
    }
    return line;
  }
  const selectedX = x(points.findIndex(p => p.day === selected.end));
  return <figure className="pl-chart">
    <figcaption><b>同额资金走势</b><span>账户权益 <i /> 沪深300</span></figcaption>
    <svg viewBox="0 0 685 145" role="img" aria-label="账户权益与同额资金持有沪深300的收盘走势">
      {(high === low ? [low] : [low, (low + high) / 2, high]).map(v => <g key={v}>
        <line x1="68" x2="668" y1={y(v)} y2={y(v)} /><text x="60" y={y(v) + 4} textAnchor="end">{amount(v)}</text>
      </g>)}
      <path d={path('index')} className="pl-index-line"/><path d={path('account')} className="pl-account-line"/>
      <line x1={selectedX} x2={selectedX} y1="12" y2="117" className="pl-marker"/>
      <circle cx={selectedX} cy={y(selected.closing)} r="4" />
      <text x="68" y="138">{r.start}</text><text x="668" y="138" textAnchor="end">{r.end}</text>
    </svg>
  </figure>;
}

function DayDetail({ d, names }: { d: Interval; names: Ready['names'] }) {
  return <section className="pl-detail" aria-label="所选区间贡献">
    <div className="pl-detail-head"><h5>{d.end} 损益明细</h5><span>{d.start} 收盘起</span></div>
    <p>账户 <b>{amount(d.net, true)}</b> 元，沪深300 <b>{amount(d.market, true)}</b> 元，差额 <b>{amount(d.gap, true)}</b> 元。</p>
    {d.stocks === null ? <p className="pl-note">缺少可核对的起止持仓估值或逐笔成交，个股贡献待核实。</p> :
      d.stocks.length ? <div className="pl-stock-scroll"><table>
        <thead><tr><th>股票</th><th>期末市值</th><th>扣费后贡献</th><th>其中费用</th></tr></thead>
        <tbody>{d.stocks.map(s => <tr key={s.code}>
          <th>{names[s.code] || '名称待补'}{s.stale && <small>沿用最近估值</small>}</th>
          <td title={'期初市值 ' + amount(s.openingValue)}>{amount(s.closingValue)}</td>
          <td data-sign={Math.sign(s.net)}>{amount(s.net, true)}</td><td>{amount(s.fees)}</td>
        </tr>)}</tbody>
      </table></div> : <p>两个收盘时点均为空仓，本段没有股票成交。</p>}
    <dl className="pl-detail-list">
      <div><dt>期末现金</dt><dd>{amount(d.cash)}</dd></div>
      <div><dt>成交费用{d.fills !== null && <small> · {d.fills} 笔</small>}</dt><dd>{amount(d.fees)}</dd></div>
      <div><dt>应收权益变动</dt><dd>{amount(d.rights, true)}</dd></div>
      <div><dt>账本核对差额</dt><dd>{amount(d.residual, true)}</dd></div>
    </dl>
    <small>个股净贡献已含成交费用和成交价中的滑点；加上应收权益变动与核对差额，可还原账户净损益。</small>
  </section>;
}

function Results({ r, onRange }: { r: Ready; onRange: (start: string, end: string) => void }) {
  const [sort, setSort] = useState<'gap' | 'date'>('gap');
  const [picked, pick] = useState('');
  const sorted = [...r.rows].sort((a, b) => {
    if (sort === 'date') {
      return b.end.localeCompare(a.end);
    }
    if (a.gap === null || b.gap === null) {
      return Number(a.gap === null) - Number(b.gap === null) || b.end.localeCompare(a.end);
    }
    return Math.abs(b.gap) - Math.abs(a.gap) || b.end.localeCompare(a.end);
  });
  const selected = r.rows.find(d => d.end === picked) ?? sorted[0];
  return <>
    <div className="pl-range">
      <label>期初收盘<select value={r.start} onChange={e => onRange(e.target.value, r.end)}>
        {r.dates.filter(d => d < r.end).map(d => <option key={d}>{d}</option>)}
      </select></label>
      <label>期末收盘<select value={r.end} onChange={e => onRange(r.start, e.target.value)}>
        {r.dates.filter(d => d > r.start).map(d => <option key={d}>{d}</option>)}
      </select></label>
      <small>基准已对齐 {r.covered} / {r.rows.length} 段</small>
    </div>
    <div className="pl-overview">
      <div><small>期末账户权益</small><strong>¥ {amount(r.closing)}</strong><span>期初 ¥ {amount(r.opening)}</span></div>
      <div><small>账户净损益</small><strong data-sign={Math.sign(r.net)}>{amount(r.net, true)}</strong><span>区间收益 {rate(r.net, r.opening)}</span></div>
      <div><small>沪深300同期损益</small><strong>{amount(r.market, true)}</strong><span>指数收益 {rate(r.market, r.opening)}</span></div>
      <div><small>相对沪深300差额</small><strong data-sign={Math.sign(r.gap ?? 0)}>{amount(r.gap, true)}</strong><span>{r.gap === null ? '端点指数行情不全' : '收益率差 ' + amount(r.gap * 100 / r.opening, true) + ' 个百分点'}</span></div>
    </div>
    <EquityChart r={r} selected={selected}/>
    <div className="pl-caption"><span>收盘最大回撤 <b>{rate(r.maxDrawdown, 1)}</b></span><span>区间成交费用 <b>¥ {amount(r.fees)}</b></span></div>
    <div className="pl-workbench">
      <section className="pl-days">
        <div className="pl-detail-head"><h5>逐日差额</h5><select aria-label="逐日排序" value={sort} onChange={e => setSort(e.target.value as typeof sort)}>
          <option value="gap">按差额绝对值</option><option value="date">按日期倒序</option>
        </select></div>
        <div className="pl-days-scroll"><table>
          <thead><tr><th>期末收盘</th><th>账户损益</th><th>收益差额</th></tr></thead>
          <tbody>{sorted.map(d => <tr key={d.end} data-selected={d.end === selected.end}>
            <th><button type="button" aria-pressed={d.end === selected.end} onClick={() => pick(d.end)}>{d.end}{!d.daily && <small>跨收盘缺口</small>}</button></th>
            <td>{amount(d.net, true)}</td><td data-sign={Math.sign(d.gap ?? 0)}>{amount(d.gap, true)}</td>
          </tr>)}</tbody>
        </table></div>
      </section>
      <DayDetail d={selected} names={r.names}/>
    </div>
    <details><summary>区间与核对口径</summary><p>金额单位为元。双方从期初收盘权益起算，期初当日交易已反映在起点。沪深300按本地归档的价格指数计算，期末按分取整。基准覆盖完整时，逐段差额能加回区间差额。</p>
      <p>只采用有记录的收盘估值，缺少中间收盘时标明跨期。基准缺少中间报价时，对应区间留空。最大回撤取区间内已观测的收盘权益。</p></details>
  </>;
}

interface LedgerProps {
  version: number;
  latestClose?: string;
  stockNames?: Record<string, string>;
}

export function PerformanceLedger({ version, source, latestClose, stockNames }: LedgerProps & { source: Source }) {
  const [range, setRange] = useState({ start: '', end: '' });
  const [attempt, retry] = useState(0);
  const [result, setResult] = useState<{ key: string; data?: Report; error?: string }>();
  const query = new URLSearchParams({ source });
  if (range.start && range.end) {
    query.set('start', range.start);
    query.set('end', range.end);
  }
  const path = '/api/quant/paper/versions/' + version + '/performance-ledger?' + query;
  const key = [path, attempt, latestClose].join('|');
  useEffect(() => {
    const ctrl = new AbortController();
    api<Report>(path, { signal: ctrl.signal }).then(data => {
      if (!ctrl.signal.aborted) {
        setResult({ key, data });
      }
    }).catch(e => {
      if (!ctrl.signal.aborted) {
        setResult({ key, error: e instanceof Error ? e.message : '读取收盘账本失败' });
      }
    });
    return () => ctrl.abort();
  }, [key, path]);
  const current = result?.key === key ? result : undefined;
  return <section className="perf-ledger" aria-label="区间绩效与逐日核对">
    <div className="pl-title"><span>{source === 'HISTORY' ? '历史回测' : '持续模拟'} · 收盘账本</span><h4>区间绩效与逐日核对</h4></div>
    {!current ? <p role="status">正在核对账户与指数的收盘记录…</p> :
      current.error ? <p role="alert">{current.error} <button type="button" onClick={() => retry(v => v + 1)}>重试</button>
        {range.start && <button type="button" onClick={() => setRange({ start: '', end: '' })}>恢复默认区间</button>}</p> :
      current.data?.state === 'READY' ? <Results key={key} r={{ ...current.data, names: { ...stockNames, ...current.data.names } }}
        onRange={(start, end) => setRange({ start, end })}/> :
      <p>目前有 {current.data?.dates.length ?? 0} 个有效收盘日，至少需要两个才能核对区间收益。</p>}
  </section>;
}

export function ForwardPerformanceLedger(props: LedgerProps) {
  const [open, setOpen] = useState(false);
  return <details onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>查看模拟区间绩效与逐日核对</summary>
    {open && <PerformanceLedger key={props.version} {...props} source="FORWARD"/>}
  </details>;
}
