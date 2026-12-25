import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import type { Horizon, SelectionPeriod } from './MomentumSelection';
import { Value } from './MomentumValue';
import { PollColumns, PollEvidence, PollNote, type PollWindow } from './PollEvidence';
import './MomentumExecution.css';

type Counts = {
  candidates: number; buyable: number; submitted: number; filled: number; outside: number; pending: number;
  gates: Record<string, number>; overCap: Record<string, number>;
  rejections: Record<string, number>; buyableRejections: Record<string, number>;
};
type Member = {
  code: string; score: number; rank: number; lot: number; minimum: number; availableCash: number;
  gate: string; overCap: boolean; free: number; budget?: number; available?: string;
  resolved?: string; quantity?: number; price?: number; fee?: number; rejected?: string;
  windows?: PollWindow[];
};
type Decision = {
  at: string; engine: string; cash: number; cap: number; held: number; pending: number; members: Member[];
};
type Comparison = {
  times: string[]; omitted: string[]; days: number; counts: Counts;
  high?: number; ready?: number; filled?: number; parts?: Record<string, number>;
};
type Report = {
  fingerprint: string; first: string; end: string; slots: number; totals: Counts;
  decisions: Record<string, Decision>; horizons: Record<Horizon, Comparison>;
};
export type ExecutionSource = { version: number; fingerprint: string; forward: boolean };
type Props = ExecutionSource & { period: SelectionPeriod; horizon: Horizon };

const buyable = '预计可买';
const stamp = (at: string) => at.slice(0, 16).replace('T', ' ');
const reasons = (counts: Record<string, number>) => Object.entries(counts).map(([reason, n]) => reason + ' ' + n).join('、');

function matches(m: Member, filter: string) {
  switch (filter) {
    case 'all': return true;
    case 'rejected': return !!m.rejected;
    case 'missed': return m.gate === buyable && !!m.rejected;
    case 'over': return m.overCap;
    default: return m.gate === filter;
  }
}

function Order({ row }: { row: Member }) {
  if (row.budget == null) {
    return <>未下单</>;
  }
  return <>
    {row.quantity != null ? <span className="mt-filled" title={'费用 ' + row.fee?.toFixed(2) + ' 元'}>
      成交 {row.quantity} 股 × {row.price?.toFixed(4)} 元
    </span> : row.rejected ?? '期末待定'}
    <small>{row.available?.slice(11, 19)} 可用{row.resolved && ' → ' + stamp(row.resolved).slice(5)}</small>
  </>;
}

function Candidates({ decision: d, filter }: { decision: Decision; filter: string }) {
  return <>
    <div className="mt-marks">
      <strong>现金 {d.cash.toFixed(2)} · 单席上限 {d.cap.toFixed(2)} 元</strong>
      <span>持仓 {d.held} · 在途 {d.pending} · {d.engine}</span>
    </div>
    <div className="mt-table"><table aria-label="逐股可买条件与模拟委托">
      <thead><tr><th>排名 / 证券</th><th>余席</th><th>一手 / 元</th><th>可用 / 元</th><th>信号时判断</th><th>模拟执行</th></tr></thead>
      <tbody>{d.members.map(m => <tr key={m.code} data-active={filter !== 'all' && matches(m, filter)}>
        <td>{m.rank} · {m.code}<small>得分 {m.score.toFixed(3)}</small></td>
        <td>{m.free}</td>
        <td className={m.overCap ? 'mt-warn' : ''}>{m.minimum.toFixed(2)}<small>{m.lot} 股{m.overCap && ' · 超限'}</small></td>
        <td>{m.availableCash.toFixed(2)}{m.budget != null && <small>委托 {m.budget.toFixed(2)}</small>}</td>
        <td>{m.gate}</td><td><Order row={m} /></td>
      </tr>)}</tbody>
    </table></div>
  </>;
}

function ExpiryAudit({ frames, filter, selected, pick }: {
  frames: Decision[]; filter: string; selected: Decision; pick: (at: string) => void;
}) {
  const orders = frames.flatMap(d => d.members
    .filter(m => m.windows && matches(m, filter))
    .map(row => ({ at: d.at, row })));
  if (!orders.length) {
    return null;
  }
  return <>
    <div className="mt-marks"><strong>过期买单 · {orders.length} 笔</strong>
      <span>信号可用后 5 至 10 分钟内收线 · 选择信号核对上方候选</span>
    </div>
    <div className="mt-scroll mt-expiries"><table aria-label="过期买单与共同轮询">
      <thead><tr><th>信号</th><th>证券</th><th>可用</th><th>合规收线</th><PollColumns /></tr></thead>
      <tbody>{orders.flatMap(({ at, row }) => (row.windows?.length ? row.windows : [null]).map(w =>
        <tr key={[at, row.code, w?.at].join('/')} data-active={at === selected.at}>
          <th scope="row"><button aria-pressed={at === selected.at} onClick={() => pick(at)}>{stamp(at)}</button></th>
          <td>{row.code}</td><td>{row.available?.slice(11, 19)}</td>
          {w ? <><td>{w.at.slice(11, 16)}</td><PollEvidence evidence={w} /></> :
            <td colSpan={4}>当日没有符合时限的完整五分钟区间</td>}
        </tr>))}</tbody>
    </table></div>
    <PollNote />
  </>;
}

function Ledger({ frames, counts: c, parts }: { frames: Decision[]; counts: Counts; parts?: Record<string, number> }) {
  const [filter, choose] = useState('all');
  const [at, pick] = useState('');
  const options = frames.filter(d => d.members.some(m => matches(m, filter)));
  const decision = options.find(d => d.at === at) ?? options[0];
  const gates = Object.entries(c.gates).sort(([, a], [, b]) => b - a);
  const sum = (items: Record<string, number>) => Object.values(items).reduce((acc, n) => acc + n, 0);
  function button(key: string, label: string) {
    return <button aria-pressed={filter === key} onClick={() => { choose(key); pick(''); }}>{label}</button>;
  }
  if (!frames.length) {
    return <p role="status">区间内没有达标候选。</p>;
  }
  return <>
    <div className="mt-meta">
      <strong>候选 {c.candidates} 席次 · 预计可买 {c.buyable}</strong>
      <span>模拟委托 {c.submitted} 笔 · 成交 {c.filled} · 待定 {c.pending}</span>
      {c.outside > 0 && <span className="mt-warn">其中预计不可买却成交 {c.outside} 笔</span>}
      {sum(c.rejections) > 0 && <span>未成交原因 · {reasons(c.rejections)}</span>}
    </div>
    <div className="mt-detail mt-ledger">
      <div className="mt-table"><table aria-label="可买条件分解">
        <thead><tr><th>首个判断</th><th>席次</th><th>其中超限</th>{parts && <th>筛选差 / 基点</th>}</tr></thead>
        <tbody>{gates.map(([gate, count]) => <tr key={gate} data-active={filter === gate}>
          <th scope="row">{button(gate, gate)}</th>
          <td>{count}</td><td>{c.overCap[gate] ?? 0}</td>
          {parts && <td>{gate === buyable ? '参照' : <Value n={parts[gate]} />}</td>}
        </tr>)}</tbody>
      </table></div>
      <div>
        <div className="mt-filters" role="group" aria-label="筛选归因时点">
          {button('all', '全部')}
          {sum(c.overCap) > 0 && button('over', '超单席上限 ' + sum(c.overCap))}
          {sum(c.rejections) > 0 && button('rejected', '委托未成交 ' + sum(c.rejections))}
          {sum(c.buyableRejections) > 0 && button('missed', '预计可买未成交 ' + sum(c.buyableRejections))}
        </div>
        <div className="mt-meta">
          <select aria-label="归因信号时点" value={decision?.at} onChange={event => pick(event.target.value)}>
            {options.map(d => <option key={d.at} value={d.at}>{stamp(d.at)} 信号</option>)}
          </select>
          <span>{options.length} 个时点{filter !== 'all' && ' · 高亮匹配的候选'}</span>
          {filter === 'missed' && <span>{reasons(c.buyableRejections)}</span>}
        </div>
        {decision && <Candidates decision={decision} filter={filter} />}
      </div>
    </div>
    <p>按原顺序记录首个限制。超限指按信号收盘价估算的一手成本（含滑点、佣金）超过单席上限，与首个限制重叠。余席和可用金额已扣除在途及前排委托预留。旧版可能先下单再验资。</p>
    {decision && <ExpiryAudit frames={options} filter={filter} selected={decision} pick={pick} />}
  </>;
}

function Attribution({ report, horizon }: { report: Report; horizon: Horizon }) {
  const s = report.horizons[horizon];
  const [full, showAll] = useState(false);
  const all = full || !s.times.length;
  const frames = Object.values(report.decisions);
  return <>
    <div className="mt-filters mt-scope" role="group" aria-label="成交归因范围">
      <button disabled={!s.times.length} aria-pressed={!all} onClick={() => showAll(false)}>
        同批买入 · {s.times.length} 个时点 / {s.days} 天
      </button>
      <button aria-pressed={all} onClick={() => showAll(true)}>全段候选 · {frames.length} 个时点</button>
      {s.omitted.length > 0 && <span>无预计可买股，剔除 {s.omitted.length} 个买入时点</span>}
    </div>
    {!s.times.length && <p role="status">当前终点没有同时满足预计可买、模拟买入和价格完整的时点，仅展示全段候选。</p>}
    {all ? <p>全段包含未下单、未成交和缺少终点价格的时点，不随观察终点变化。重复入选分别计数。</p>
      : s.high != null && s.ready != null && s.filled != null && <>
        <div className="mt-bridge">
          <strong>相对原池 / 基点</strong>
          <span>高分组 <Value n={s.high} /></span><span>预计可买 <Value n={s.ready} /></span>
          <span>买入股 <Value n={s.filled} /></span>
          <span>筛选差 <Value n={s.ready - s.high} /></span><span>撮合差 <Value n={s.filled - s.ready} /></span>
        </div>
        <p>筛选差为预计可买减高分组，撮合差为买入股减预计可买。统一用开盘价，未扣费和滑点，先日内平均再按日等权。各限制对筛选差的贡献不代表放宽限制可赚回的收益。</p>
      </>}
    <Ledger key={all ? 'full' : horizon} frames={all ? frames : s.times.map(at => report.decisions[at])}
      counts={all ? report.totals : s.counts} parts={all ? undefined : s.parts} />
  </>;
}

export function MomentumExecution({ version, fingerprint, forward, period, horizon }: Props) {
  const [result, set] = useState<Report | { reason: string }>();
  const [error, fail] = useState('');
  const [attempt, retry] = useState(0);
  const { first, end, slots, horizons } = period;
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    api<Report | { reason: string }>('/api/quant/paper/versions/desk-studies', {
      method: 'POST', signal, body: JSON.stringify({
        mode: 'momentumExecution', version, cohortWindow: forward ? 'registered' : 'prior', date: forward ? end : undefined,
      }),
    }).then(data => {
      if (signal.aborted) {
        return;
      }
      if (!('reason' in data) && (data.fingerprint !== fingerprint || data.first !== first ||
          data.end !== end || data.slots !== slots || !sameSamples(data, horizons))) {
        fail('成交归因与当前选股实验的登记或区间不一致，请刷新实验。');
        return;
      }
      set(data);
    }).catch(e => {
      if (!signal.aborted) {
        fail(String(e));
      }
    });
    return () => controller.abort();
  }, [version, fingerprint, forward, first, end, slots, horizons, attempt]);
  if (error) {
    return <p role="alert">{error} <button onClick={() => { fail(''); retry(attempt + 1); }}>重试</button></p>;
  }
  if (!result) {
    return <p role="status">正在按信号时点核对席位、预算和模拟委托…</p>;
  }
  if ('reason' in result) {
    return <p role="status">{result.reason}</p>;
  }
  return <Attribution report={result} horizon={horizon} />;
}

function sameSamples(report: Report, horizons: SelectionPeriod['horizons']) {
  return (Object.keys(horizons) as Horizon[]).every(key => {
    const { times, omitted } = report.horizons[key];
    const signals = new Set([...times, ...omitted]);
    const matches = horizons[key].matches;
    return signals.size === matches.length && times.length + omitted.length === matches.length &&
      matches.every(m => signals.has(m.at) && report.decisions[m.at]?.members.length === m.members.length &&
        m.members.every((stock, index) => {
          const row = report.decisions[m.at].members[index];
          return row.code === stock.code && (row.quantity ?? 0) === stock.quantity;
        }));
  });
}
