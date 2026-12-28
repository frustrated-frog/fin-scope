import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import { TerminalSeries } from './TerminalSeries';
import { OpeningDecisions, OpeningEffects, type LotDecision } from './OpeningEffects';
import { RevisionEvidence } from './RevisionEvidence';
import { ReviewBasisEvidence } from './ReviewBasisEvidence';
import { StrategyValidation, type Validation } from './StrategyValidation';
import './TradeReview.css';

type Phase = 'development' | 'holdout';
const sources = { minute: '五分钟复验', daily: '日线近似', forward: '模拟账本' };
export type TrialSource = keyof typeof sources;
type Moves = (number | null)[];
type Trade = {
  code: string; start: string; end?: string; path: [string, number, number][];
  net: number; peak: number; trough: number; giveback: number; fees: number;
  commission: number | null; tax: number | null; slippage: number | null; dividends: number;
  entryChange?: Moves; afterExit?: Moves;
};
type Switch = {
  day: string; buys: string[]; sales: string[]; alternative?: string; source?: 'SCREEN' | 'RANK';
  bought: Moves; held: Moves; missed: Moves;
};
type Review = {
  trades: Trade[]; switches?: Switch[]; closed: number; wins: number; closedNet: number;
  openNet: number; lossFromEntry: number; turnedLoss: number; unallocated: number;
};
type Row = {
  rule: string; label: string; description?: string; reason?: string;
  net?: number; start?: string; end?: string; fees?: number; fills?: number; maximumDrawdown?: number;
  changes?: string[]; series?: number[]; benchmark?: number; review?: Review;
  windows?: {start: string; end: string; net: number; original: number; benchmark: number}[];
};
type OrderResult = {
  action: string; quantityRequested: number | null; quantity?: number; price?: number; fee?: number;
  fillStatus: string; reason: string | null;
};
type OrderDifference = { day: string; code: string; side: string; strategy: OrderResult[]; control: OrderResult[] };
type PartialSale = {
  day: string; code: string; prior: string; target: number | null; before: number; after: number;
  opening: number | null; price: number; fee: number;
};
type Report = {
  job: number; capital: number; days?: string[]; benchmark?: number[]; rows: Row[];
  names: Record<string, string>; originalUnresolved?: number;
  differences?: OrderDifference[];
  partialSales?: PartialSale[];
  lotDecisions?: LotDecision[];
  stockEffects?: { code: string; net: number }[];
};
type Names = Report['names'];
const signed = (v: number) => (v > 0 ? '+' : '') + v.toFixed(2);
const pct = (v: number) => signed(v * 100) + '%';
const cash = (v: number | null) => v == null ? '—' : v.toFixed(2);
const stock = (names: Names, code: string) => names[code] ? names[code] + ' ' + code : code;

function value(v?: number | null, asCash = false) {
  if (v == null) {
    return <span title="超出本段、缺少同期行情或没有可比对象">—</span>;
  }
  return <span className={v > 0 ? 'positive' : v < 0 ? 'negative' : ''}>{asCash ? signed(v) : pct(v)}</span>;
}

function TradeDetail({ trade, names }: { trade: Trade; names: Names }) {
  const [cursor, pick] = useState(trade.path.length - 1);
  const point = trade.path[cursor];
  return <div className="tr-path">
    <div className="tr-line"><strong>{stock(names, trade.code)}</strong>
      <span>{trade.start} 至 {trade.end ?? '仍持有'}</span><b>{point[2]} 股</b></div>
    {trade.path.length === 1 ? <div className="tr-first">
      <span>首日收盘 · 元</span>
      <div><span>扣费前盈亏{trade.slippage != null && '（不含滑点）'}</span>
        {value(trade.net + trade.fees + (trade.slippage ?? 0), true)}</div>
      <div><span>交易成本{trade.slippage == null && '（仅税费）'}</span>
        {value(-trade.fees - (trade.slippage ?? 0), true)}</div>
      <div><strong>首日净额</strong>{value(trade.net, true)}</div>
    </div> : <TerminalSeries labels={trade.path.map(p => p[0])} selected={cursor} onPick={pick} format={signed}
      baseline={0} title="收盘累计净额 · 元" height={132}
      lines={[{ name: '累计净额', color: 'var(--st-cyan)', values: trade.path.map(p => p[1]), area: true }]} />}
    <div className="tr-line"><span>最高 {value(trade.peak, true)}</span><span>最低 {value(trade.trough, true)}</span>
      <span>回吐 {cash(trade.giveback)}</span><span>分红 {cash(trade.dividends)}</span></div>
    <div className="tr-line"><span>佣金 {cash(trade.commission)}</span><span>印花税 {cash(trade.tax)}</span>
      <span>滑点 {cash(trade.slippage)} 元</span><small>均已计入</small></div>
    {trade.entryChange && <div className="tr-line"><span>相对建仓日开盘</span>
      {trade.entryChange.map((v, i) => <span key={i}>{['早 1 日', '晚 1 日', '晚 3 日', '晚 5 日'][i]} {value(v)}</span>)}</div>}
    {trade.afterExit && <div className="tr-line"><span>相对清仓日开盘</span>
      {trade.afterExit.map((v, i) => <span key={i}>+{[1, 3, 5][i]} 日 {value(v)}</span>)}</div>}
  </div>;
}

function Trades({ review, names }: { review: Review; names: Names }) {
  const [filter, setFilter] = useState('全部');
  const [id, select] = useState('');
  const key = (t: Trade) => t.start + t.code;
  const group = (t: Trade) => !t.end ? '持有中' : t.net >= 0 ? '非亏损' : t.peak > 0 ? '盈转亏' : '未曾盈利';
  const trades = review.trades.filter(t => filter === '全部' || group(t) === filter);
  const active = trades.find(t => key(t) === id) ?? trades[0];
  return <div className="tr-split">
    <div>
      <div className="tr-line"><strong>交易路径 · 元</strong>
        <select aria-label="按交易结果筛选" value={filter} onChange={e => setFilter(e.target.value)}>
          {['全部', '持有中', '盈转亏', '未曾盈利', '非亏损'].map(g => <option key={g}>{g}</option>)}
        </select><span>{trades.length} 笔</span>
      </div>
      <div className="tr-scroll"><table aria-label="建仓至清仓">
        <thead><tr>{['证券', '建仓日', '结果', '最高', '最低', '回吐', '净额'].map(h => <th key={h}>{h}</th>)}</tr></thead>
        <tbody>{trades.map(t => <tr key={key(t)} data-current={active === t} onClick={() => select(key(t))}>
          <th><button type="button" aria-pressed={active === t} title={stock(names, t.code)}
            onClick={() => select(key(t))}>{names[t.code] ?? t.code}</button></th>
          <td>{t.start.slice(5)}</td><td>{group(t)}</td><td>{value(t.peak, true)}</td>
          <td>{value(t.trough, true)}</td><td>{cash(t.giveback)}</td><td>{value(t.net, true)}</td>
        </tr>)}</tbody>
      </table></div>
      {!active && <p>本段没有符合筛选条件的交易。</p>}
    </div>
    {active && <TradeDetail key={key(active)} trade={active} names={names} />}
  </div>;
}

function Switches({ rows, names }: { rows: Switch[]; names: Names }) {
  const [index, setIndex] = useState(1);
  const list = (codes: string[]) => codes.map(c => names[c] ?? c).join('、') || '—';
  return <>
    <div className="tr-line"><span>同日开盘至后续收盘 · 等权价格涨跌幅</span>
      <div className="dr-phase">{[1, 3, 5].map((h, i) =>
        <button type="button" key={h} aria-pressed={index === i} onClick={() => setIndex(i)}>+{h} 日</button>)}</div>
      <small>未选股取前一收盘排名中首只未持有且未入选的股票。排名用尽时单列初筛首选。</small></div>
    <div className="tr-scroll"><table aria-label="换仓与未选股走势">
      <thead><tr>{['开盘日', '新开仓', '新仓走势', '同期卖清', '若续持', '新仓减续持', '未选股', '来源', '未选股走势']
        .map(h => <th key={h}>{h}</th>)}</tr></thead>
      <tbody>{rows.map(r => {
        const bought = r.bought[index], held = r.held[index];
        return <tr key={r.day}><th>{r.day}</th><td>{list(r.buys)}</td><td>{value(bought)}</td>
          <td>{list(r.sales)}</td><td>{value(held)}</td>
          <td>{bought == null || held == null ? '—' : <span className={bought > held ? 'positive' : bought < held ? 'negative' : ''}>
            {signed((bought - held) * 100)} 个百分点</span>}</td>
          <td>{r.alternative ? stock(names, r.alternative) : '—'}</td>
          <td>{r.source === 'RANK' ? '策略排名' : r.source ? '初筛' : '—'}</td><td>{value(r.missed[index])}</td></tr>;
      })}</tbody>
    </table></div>
    {!rows.length && <p>本段没有可对照的新开仓。</p>}
  </>;
}

function Windows({ row, data }: { row: Row; data: Report }) {
  const [cursor, pick] = useState((data.days?.length ?? 1) - 1);
  if (!row.series || !data.days || !data.benchmark) {
    return null;
  }
  const lines = [{ name: row.label, color: 'var(--st-cyan)', values: row.series.map(v => v - 1) }];
  const counterpart = row.rule === 'BASE' && data.rows.find(r => r.rule === 'CONTROL');
  const base = counterpart || data.rows[0];
  const comparisons = counterpart ? new Map(counterpart.windows?.map(w => [w.start, w.net])) : undefined;
  if (row !== base && base.series) {
    lines.push({name: base.label, color: 'var(--st-accent)', values: base.series.map(v => v - 1)});
  }
  lines.push({name: '沪深 300', color: 'var(--st-muted)', values: data.benchmark.map(v => v - 1)});
  return <div className="tr-split">
    <TerminalSeries labels={data.days} lines={lines} selected={cursor} onPick={pick} format={pct}
      baseline={0} title="累计扣费收益" height={190} />
    <div><div className="tr-line">每 5 个交易日取一个 10 日窗口 · 窗口重叠，沿用实际持仓</div>
      <div className="tr-scroll"><table aria-label="滚动十日比较">
        <thead><tr><th>区间</th><th>所选</th><th>{base.label}</th><th>沪深 300</th></tr></thead>
        <tbody>{row.windows?.map(w => <tr key={w.start}><th>{w.start} 至 {w.end}</th><td>{value(w.net)}</td>
          <td>{value(comparisons ? comparisons.get(w.start) : w.original)}</td><td>{value(w.benchmark)}</td></tr>)}</tbody>
      </table></div>
      {!row.windows?.length && <p>不足十日或原策略缺少完整数据。</p>}</div>
  </div>;
}

function OrderCell({ orders }: { orders: OrderResult[] }) {
  return <td>{orders.length ? orders.map((event, index) => <div key={index}>
    {event.action === '成交' ?
      <>{event.quantity} / {event.quantityRequested ?? '未知'} 股 · {event.price?.toFixed(4)} 元 · 税费 {event.fee?.toFixed(2)} 元
        {event.fillStatus === 'PARTIAL' && ' · 部分成交'}</> :
      <>未成交 · {event.reason ?? '原因未记录'}</>}
  </div>) : '无委托'}</td>;
}

function OrderComparison({ data }: { data: Report }) {
  const [code, setCode] = useState('');
  const differences = data.differences ?? [];
  const sales = data.partialSales ?? [];
  const lots = data.lotDecisions ?? [];
  const effects = data.stockEffects ?? [];
  const codes = [...new Set([...differences, ...sales, ...lots, ...effects].map(d => d.code))].sort();
  const filtered = differences.filter(d => !code || d.code === code);
  const reductions = sales.filter(d => !code || d.code === code);
  return <>
    <div className="tr-line"><strong>同日委托差异</strong>
      <select aria-label="按差异证券筛选" value={code} onChange={e => setCode(e.target.value)}>
        <option value="">所有证券 · {codes.length} 只</option>
        {codes.map(c => <option key={c} value={c}>{stock(data.names, c)}</option>)}
      </select>
      <span>成交股数 / 委托股数 · 成交价 · 税费</span>
      <small>按交易日、证券及方向对齐，仅列有差异的委托。相同目标可能因现金或持仓不同产生不同成交。</small>
    </div>
    {data.lotDecisions && <OpeningDecisions rows={lots} names={data.names} code={code} effects={effects} select={setCode} />}
    {filtered.length ? <div className="tr-scroll"><table aria-label="新旧版本委托对照">
      <thead><tr><th>开盘日</th><th>证券</th><th>方向</th><th>{data.rows[0].label}</th><th>{data.rows[1].label}</th></tr></thead>
      <tbody>{filtered.map(r => <tr key={r.day + r.code + r.side}>
        <th>{r.day}</th><td>{stock(data.names, r.code)}</td><td>{r.side === 'BUY' ? '买入' : '卖出'}</td>
        <OrderCell orders={r.strategy} /><OrderCell orders={r.control} />
      </tr>)}</tbody>
    </table></div> : <p>{code ? '该证券两组委托和成交一致。' : '该阶段两组委托和成交一致。'}</p>}
    {!!reductions.length && <>
      <div className="tr-line"><strong>原主策略部分减仓 · {reductions.length} 笔</strong>
        <small>仅列卖出股数与持仓变动一致的记录。收盘目标权重不变，开盘换算为整手后仍可能减仓。</small></div>
      <div className="tr-scroll"><table aria-label="原主策略部分减仓">
        <thead><tr><th>证券</th><th>决策日</th><th>目标权重</th><th>开盘日</th><th>开盘价 / 元</th>
          <th>减仓前后 / 股</th><th>卖出 / 股</th><th>成交价 / 元</th><th>税费 / 元</th></tr></thead>
        <tbody>{reductions.map(r => <tr key={r.day + r.code}>
          <th>{stock(data.names, r.code)}</th><td>{r.prior}</td><td>{r.target == null ? '未发新目标' : (100 * r.target).toFixed(2) + '%'}</td>
          <td>{r.day}</td><td>{r.opening?.toFixed(2) ?? '未记录'}</td><td>{r.before} → {r.after}</td>
          <td>{r.before - r.after}</td><td>{r.price.toFixed(4)}</td><td>{r.fee.toFixed(2)}</td>
        </tr>)}</tbody>
      </table></div>
    </>}
  </>;
}

function ReviewBody({ data, source, rule, select, paired }: {
  paired: boolean;
  data: Report; source: TrialSource; rule: string; select: (rule: string) => void;
}) {
  const [tab, changeTab] = useState(data.lotDecisions && data.differences ? '委托差异' : '逐笔复盘');
  const active = data.rows.find(r => r.rule === rule) ?? data.rows[0];
  const live = source === 'forward';
  if (!active) {
    return <p>该研究尚无模拟账户。</p>;
  }
  const review = active.review;
  const opening = !!data.lotDecisions && data.rows.length === 2;
  const base = data.rows[opening ? 1 : 0];
  const relative = opening ? '较原主策略 / 元' : paired ? '较主策略 / 元' : '较原版 / 元';
  const changeDays = (r: Row) => opening ? base.changes : r.changes;
  const tabs = ['逐笔复盘', '换仓与错失', '滚动收益'];
  if (data.differences && data.rows.length === 2) {
    tabs.push('委托差异');
  }
  return <>
    <div className="tr-line tr-meta">
      <span>{live ? (active.start ? active.start + ' 至 ' + active.end : '等待收盘') :
        data.days?.[0] + ' 至 ' + data.days?.[data.days.length - 1]} · 收盘估值</span>
      <span>本金 {data.capital.toLocaleString('zh-CN')} 元</span>
      <span>沪深 300 {value(live ? active.benchmark : (data.benchmark?.length ? data.benchmark[data.benchmark.length - 1] - 1 : null))}</span>
      <small>{live ? '按账户独立核算，未归属权益单列' :
        (source === 'minute' ? '未复权首根五分钟 · 成交量上限 5%' : '未复权日线开盘 · 前日成交量上限 1%') + ' · 历史区间已复用'}</small>
    </div>
    {live ? <div className="tr-line dr-phase">{data.rows.map(r =>
      <button key={r.rule} type="button" aria-pressed={r === active} onClick={() => select(r.rule)}>{r.label} {value(r.net)}</button>)}</div> :
      <div className="tr-scroll"><table aria-label={paired ? '主策略与同条件对照' : '单项规则与原策略比较'}>
        <thead><tr>{['规则', '扣费收益', relative, '最大回撤', '税费 / 元', '成交笔数', '成交变化日', '清仓笔数', '盈转亏', '从未盈利亏损']
          .map(h => <th key={h}>{h}</th>)}</tr></thead>
        <tbody>{data.rows.map(r => <tr key={r.rule} data-current={r === active} onClick={() => select(r.rule)}>
          <th><button type="button" aria-pressed={r === active} onClick={() => select(r.rule)}>{r.label}</button></th>
          {r.reason ? <td colSpan={9}>{r.reason}</td> : <>
            <td>{value(r.net)}</td><td>{r.net != null && base.net != null ? value((r.net - base.net) * data.capital, true) : '—'}</td>
            <td>{value(r.maximumDrawdown == null ? null : -r.maximumDrawdown)}</td><td>{r.fees?.toFixed(2)}</td>
            <td>{r.fills}</td><td title={r === base ? undefined : changeDays(r)?.join('、')}>{r === base ? '—' : changeDays(r)?.length ?? '—'}</td>
            <td>{r.review?.closed}</td><td>{r.review?.turnedLoss}</td><td>{r.review?.lossFromEntry}</td>
          </>}
        </tr>)}</tbody>
      </table></div>}
    <div className="tr-line"><strong>{active.label}</strong><span>{active.description ?? active.reason}</span>
      {active !== base && changeDays(active)?.length === 0 && <small>本段成交与{opening ? '原主策略' : paired ? '主策略' : '原版'}相同</small>}
    {review && <><span>清仓 {value(review.closedNet, true)} 元</span><span>在持 {value(review.openNet, true)} 元</span>
        {!!review.unallocated && <span>未分摊 {value(review.unallocated, true)} 元</span>}</>}</div>
    {!live && !!data.originalUnresolved && <div className="tr-line">
      <small>原档案有 {data.originalUnresolved} 个持仓股日的权益待核实。复验只展示权益已核实、价格完整的结果。</small>
    </div>}
    {review && <>
      {!live && <div className="tr-line"><div className="dr-phase">{tabs.map(t =>
        <button key={t} type="button" aria-pressed={tab === t} onClick={() => changeTab(t)}>{t}</button>)}</div>
        {tab !== '委托差异' && <small>收盘极值以零为起点。时点对照为前复权价格变化，早买仅作事后观察。超出区间或缺行情显示 —。</small>}</div>}
      {live || tab === '逐笔复盘' ? <Trades key={active.rule} review={review} names={data.names} /> :
        tab === '委托差异' ? <OrderComparison data={data} /> :
        tab === '换仓与错失' ? <Switches rows={review.switches ?? []} names={data.names} /> :
          <Windows key={active.rule} row={active} data={data} />}
    </>}
  </>;
}

export function TradeReview({ job, phase, onPhase, validation, suspensions, sourceSelection, personal = false, ledgerStamp = '' }: {
  personal?: boolean; ledgerStamp?: string;
  sourceSelection?: { value: TrialSource; onChange: (source: TrialSource) => void };
  job: number; phase: Phase; onPhase: (p: Phase) => void; validation?: Validation;
  suspensions?: Record<string, Record<string, number>>;
}) {
  const [localSource, setLocalSource] = useState<TrialSource>('minute');
  const source = sourceSelection?.value ?? localSource;
  const setSource = sourceSelection?.onChange ?? setLocalSource;
  const [rule, select] = useState('BASE');
  const [attempt, retry] = useState(0);
  const [loaded, setLoaded] = useState<{key: string; data?: Report; error?: string}>();
  const key = [personal, job, phase, source, attempt, source === 'forward' ? ledgerStamp : ''].join('/');
  useEffect(() => {
    const ctrl = new AbortController();
    api<Report>('/api/quant/paper/versions/desk-studies', {
      method: 'POST', signal: ctrl.signal,
      body: JSON.stringify({ mode: personal ? 'personalTrial' : 'alphaTrial', version: 1, researchJob: job, trialPhase: phase, trialSource: source }),
    }).then(data => {
      if (!ctrl.signal.aborted) {
        if (data.job !== job) {
          setLoaded({key, error: '研究编号不匹配，请重新读取'});
          return;
        }
        const rows = personal && source === 'forward'
          ? data.rows.map(row => ({...row, label: row.label.replace(/#(?=\d+$)/, 'P')}))
          : data.rows;
        setLoaded({key, data: {...data, rows}});
      }
    }).catch((e: unknown) => {
      if (!ctrl.signal.aborted) {
        setLoaded({key, error: e instanceof Error ? e.message : '复盘读取失败'});
      }
    });
    return () => ctrl.abort();
  }, [key, job, phase, source, personal]);
  return <section className="tr-panel" aria-label="策略交易复盘">
    <div className="tr-line tr-head"><h4>交易复盘 · {personal ? 'R' : '#'}{job}</h4>
      <div className="dr-phase">{(Object.keys(sources) as TrialSource[]).filter(s => !(validation || personal) || s !== 'daily').map(s =>
        <button key={s} type="button" aria-pressed={source === s} onClick={() => setSource(s)}>{sources[s]}</button>)}</div>
      {source !== 'forward' && <div className="dr-phase">{(['development', 'holdout'] as const).map(p =>
        <button key={p} type="button" aria-pressed={phase === p} onClick={() => onPhase(p)}>
          {p === 'development' ? '开发段' : '留出段'}</button>)}</div>}
    </div>
    {validation?.openingStudy && source === 'minute' && <OpeningEffects study={validation.openingStudy} phase={phase} />}
    {validation?.revision && source === 'minute' && <RevisionEvidence data={validation.revision} phase={phase} />}
    {validation?.reviewBasis && source === 'minute' &&
      <ReviewBasisEvidence key={job} data={validation.reviewBasis} phase={phase} />}
    {validation && (source === 'forward' || phase === 'holdout') &&
      <StrategyValidation data={validation} live={source === 'forward'} />}
    {source === 'minute' && suspensions && Object.keys(suspensions).length > 0 &&
      <div className="tr-line"><strong>已核实停牌</strong><span>当日不成交，按未复权收盘价估值</span>
        {Object.entries(suspensions).flatMap(([day, marks]) => Object.entries(marks).map(([code, price]) =>
          <span key={day + code}>{day} · {code} · {price.toFixed(2)} 元</span>))}
      </div>}
    {loaded?.key !== key ? <p role="status">正在读取交易账本…</p> :
      loaded.data ? <ReviewBody key={key} paired={!!validation || personal} data={loaded.data} source={source} rule={rule} select={select} /> :
        <p role="alert">{loaded.error} <button type="button" onClick={() => retry(x => x + 1)}>重新读取</button></p>}
  </section>;
}
