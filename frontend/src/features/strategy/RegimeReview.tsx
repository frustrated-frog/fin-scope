import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import type { TrialSource } from './TradeReview';
import './RegimeReview.css';

const axes = { trend: '市场趋势', rotation: '行业轮动' };
const phases = { development: '开发段', holdout: '留出段' };
type Axis = keyof typeof axes;
type Phase = keyof typeof phases;
type Query = { job: number; family: string; phase: Phase; source: TrialSource };
type Props = Query & { onPhase: (phase: Phase) => void; onForward?: () => void; settled?: string };
type Book = { fees: number; fills: number };
type Ledger = Book & {
  count: number;
  orders: { code: string; action: string; side?: string; quantity?: number; price?: number; fee?: number; reason?: string }[];
};
type Returns = { main: number; peer: number; benchmark: number; gap: number; excess: number };
type Day = Returns & {
  signal: string; day: string; trend: string; rotation: string; index20?: number; breadth?: number;
  covered?: number; universe?: number; sectors?: number; previousLeaders?: string[]; leaders?: string[];
  reason?: string; trendReason?: string; rotationReason?: string; reconstructed?: boolean; capturedAt?: string;
  strategy: Ledger; control: Ledger; changed: boolean;
};
type Group = Returns & {
  days: number; label: string; changed: number; positive: number; bestDay: string; expired: number;
  meanGap: number; withoutBest: number | null; reason?: string; strategy: Book; control: Book;
};
type Empty = { label: string; days: number; reason: string };
type Analysis = {
  base: string; end: string; opening: number[]; minimum: number; band: number;
  groups: Record<Axis, (Group | Empty)[]>; total: Group; rows: Day[];
};
type Response = Query & (Analysis | { reason: string });

function points(value: number, decimals = 2) {
  const n = Number((value * 100).toFixed(decimals));
  return <span className={n > 0 ? 'positive' : n < 0 ? 'negative' : undefined}>
    {n > 0 && '+'}{n.toFixed(decimals)}
  </span>;
}

function Orders({ title, book }: { title: string; book: Ledger }) {
  return <div>
    <b>{title}</b>　{book.count ? `成交 ${book.fills} / ${book.count} 笔 · 税费 ${book.fees.toFixed(2)} 元` : '当日无委托'}
    {book.orders.map((order, i) => <div key={i}>
      {order.code} {order.side === 'BUY' ? '买入' : order.side === 'SELL' ? '卖出' : ''}　
      {order.action === '成交' ? `${order.quantity} 股 × ${order.price} 元 · 税费 ${order.fee?.toFixed(2)} 元`
        : `未成交 · ${order.reason ?? '原因未记录'}`}
    </div>)}
    {book.count > book.orders.length && <div>仅列前 {book.orders.length} 笔，统计包含所有委托</div>}
  </div>;
}

function SessionDetail({ rows, group, axis }: { rows: Day[]; group: Group; axis: Axis }) {
  const [index, setIndex] = useState(rows.length - 1);
  const day = rows[index];
  return <section className="dr-regime-day" aria-label="环境逐日核对">
    <header>
      <strong>{group.label} · {rows.length} 日</strong>
      <span>主策略领先 {group.positive} 日　成交有差异 {group.changed} 日　双方过窗未成 {group.expired} 笔</span>
      <button type="button" disabled={!index} onClick={() => setIndex(index - 1)}>上一日</button>
      <select aria-label="组内估值日" value={index} onChange={e => setIndex(Number(e.target.value))}>
        {rows.map((row, i) => <option value={i} key={row.day}>{row.day}{row.changed ? ' · 成交有差异' : ''}</option>)}
      </select>
      <button type="button" disabled={index === rows.length - 1} onClick={() => setIndex(index + 1)}>下一日</button>
      <button type="button" onClick={() => setIndex(rows.findIndex(row => row.day === group.bestDay))}>定位最佳日</button>
    </header>
    <div className="dr-regime-split">
      <div>
        <b>{day.signal} 收盘</b> · {day.trend} / {day.rotation}
        {day.capturedAt && <> · {day.reconstructed ? '事后补建' : '开盘前归档'} {day.capturedAt.slice(0, 16).replace('T', ' ')}</>}
        <div>{day.reason ?? day.trendReason ?? <>
          沪深 300 近 20 日 {points(day.index20!)}% · 上涨占比 {(day.breadth! * 100).toFixed(1)}% · 覆盖 {day.covered}/{day.universe} 只
        </>}</div>
        {axis === 'rotation' && !day.reason && <div>{day.rotationReason ?? <>
          可比行业 {day.sectors} 个 · 五日前 {day.previousLeaders?.join('、')}<br />当期前五 {day.leaders?.join('、')}
        </>}</div>}
        <div><b>{day.day} 贡献</b> · 主 {points(day.main)}　对照 {points(day.peer)}　沪深 300 {points(day.benchmark)}　主减对照 {points(day.gap)}</div>
      </div>
      <Orders title="主策略" book={day.strategy} />
      <Orders title="对照" book={day.control} />
    </div>
  </section>;
}

function Breakdown({ data, axis, source }: { data: Analysis; axis: Axis; source: TrialSource }) {
  const [label, select] = useState('');
  const groups = [...data.groups[axis], data.total];
  const active = groups.find(group => group.label === label);
  const rows = active === data.total ? data.rows : data.rows.filter(row => row[axis] === label);
  const rebuilt = data.rows.filter(row => row.reconstructed).length;
  const scale = Math.max(1e-9, ...groups.map(row => 'gap' in row ? Math.abs(row.gap) : 0));
  return <>
    <div className="dr-regime-caption">
      <strong>{data.base} 至 {data.end} 收盘 · {data.total.days} 个收益日</strong>
      <span>{source === 'forward' ? '最近共同结算，最多 20 日' : source === 'daily' ? '历史日线开盘近似' : '历史开盘五分钟撮合'}
        {rebuilt > 0 && ` · 环境事后补建 ${rebuilt} 日`}</span>
      <span>贡献单位为百分点 · 点击组名查看逐日账本</span>
    </div>
    <div className="dr-regime-grid">
      <table aria-label={axes[axis] + '贡献'}>
        <thead><tr>
          <th scope="col">{axes[axis]}</th><th>天数</th><th>主策略</th><th>对照</th><th>沪深 300</th>
          <th title="主策略减沪深 300">超额</th><th>主减对照</th><th>日均差</th>
          <th title="剔除主减对照贡献最高的一日后，其余日期的累计差">去最佳日</th>
          <th>成交笔数</th><th>税费 / 元</th><th>样本说明</th>
        </tr></thead>
        <tbody>{groups.map(group => 'gap' in group ? <tr key={group.label}
          data-active={active === group} data-total={group === data.total}>
          <th scope="row"><button type="button" aria-pressed={active === group}
            onClick={() => select(active === group ? '' : group.label)}>{group.label} {active === group ? '−' : '+'}</button></th>
          <td>{group.days}</td><td>{points(group.main)}</td><td>{points(group.peer)}</td>
          <td>{points(group.benchmark)}</td><td>{points(group.excess)}</td>
          <td className="dr-regime-gap">{points(group.gap)}
            <i aria-hidden="true" data-up={group.gap >= 0} style={{ width: (45 * Math.abs(group.gap) / scale) + '%' }} /></td>
          <td>{points(group.meanGap, 3)}</td>
          <td title={group.bestDay}>{group.withoutBest == null ? '仅一天' : points(group.withoutBest)}</td>
          <td>{group.strategy.fills} / {group.control.fills}</td>
          <td>{group.strategy.fees.toFixed(2)} / {group.control.fees.toFixed(2)}</td>
          <td>{group.reason ?? '可作描述比较'}</td>
        </tr> : <tr key={group.label} className="dr-regime-empty"><th scope="row">{group.label}</th><td>0</td>
          <td colSpan={10}>{group.reason}</td></tr>)}</tbody>
      </table>
    </div>
    {active && 'gap' in active && rows.length > 0 &&
      <SessionDetail key={label} axis={axis} group={active} rows={rows} />}
    <div className="dr-regime-note">
      {axis === 'trend'
        ? `前收盘沪深 300 近 20 日涨跌幅在 ±${data.band * 100}% 内为震荡。区间外与个股上涨占比相互印证时记上涨或下跌，其余记分化。`
        : '比较相隔五个交易日的领涨前五行业，按行业内个股近五日涨跌幅中位数排序。榜单无交集记全部更替。'}
      <details>
        <summary>核算口径与样本要求</summary>
        期初主策略 / 对照权益 {data.opening.map(v => v.toFixed(2)).join(' / ')} 元。每日收盘权益变化除以各自期初权益，已扣税费。
        分组累计贡献可加回整段收益，两个维度分别统计。超额为主策略减沪深 300，日均差为主减对照除以组内天数，去最佳日扣除差额最高的一天。
        成交与税费按主策略 / 对照排列。每组至少 {data.minimum} 日，双方有成交、至少一天成交不同且无过窗未成，才作描述比较。
        {axis === 'trend' ? '个股上涨占比按近 20 日正收益只数计算，至少覆盖 100 只且达到股票池一半。上涨需超过一半，下跌需低于一半。'
          : '两期均需至少 10 个共同可比行业，每行业至少 10 只，共同覆盖各期至少一半股票，第五名不能并列。'}
        补建环境仅供回顾，结果不代表统计显著，也不触发调仓。
      </details>
    </div>
  </>;
}

export function RegimeReview({ job, family, phase, source, onPhase, onForward, settled }: Props) {
  const [axis, setAxis] = useState<Axis>('trend');
  const [attempt, retry] = useState(0);
  const [loaded, setLoaded] = useState<{ key: string; result: Analysis | { reason: string } }>();
  const key = [job, family, phase, source, source === 'forward' ? settled : '', attempt].join('/');
  useEffect(() => {
    const controller = new AbortController();
    api<Response>('/api/quant/paper/versions/desk-studies', {
      method: 'POST', signal: controller.signal,
      body: JSON.stringify({ mode: 'alphaRegimes', version: 1, researchJob: job, researchFamily: family,
        trialPhase: phase, trialSource: source }),
    }).then(result => {
      if (controller.signal.aborted) {
        return;
      }
      if (result.job !== job || result.family !== family || result.phase !== phase || result.source !== source) {
        setLoaded({ key, result: { reason: '环境归因与所选研究不匹配' } });
        return;
      }
      setLoaded({ key, result });
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) {
        setLoaded({ key, result: { reason: error instanceof Error ? error.message : '读取环境归因失败' } });
      }
    });
    return () => controller.abort();
  }, [job, family, phase, source, key]);
  const data = loaded?.key === key ? loaded.result : undefined;
  return <section className="dr-regime" aria-label="市场环境归因">
    <header>
      <h4>市场环境归因</h4>
      <div className="dr-phase" role="group" aria-label="环境归因维度">
        {(Object.keys(axes) as Axis[]).map(k => <button type="button" key={k}
          aria-pressed={k === axis} onClick={() => setAxis(k)}>{axes[k]}</button>)}
      </div>
      <div className="dr-phase" role="group" aria-label="环境归因阶段">
        {(Object.keys(phases) as Phase[]).map(k => <button type="button" key={k}
          aria-pressed={source !== 'forward' && k === phase} onClick={() => onPhase(k)}>{phases[k]}</button>)}
        {onForward && <button type="button" aria-pressed={source === 'forward'} onClick={onForward}>配对模拟</button>}
      </div>
    </header>
    {!data ? <p role="status">正在核对前收盘环境与配对账本…</p>
      : 'reason' in data ? <p role="status">{data.reason}　<button type="button" onClick={() => retry(attempt + 1)}>重新读取</button></p>
        : <Breakdown key={key + axis} data={data} axis={axis} source={source} />}
  </section>;
}
