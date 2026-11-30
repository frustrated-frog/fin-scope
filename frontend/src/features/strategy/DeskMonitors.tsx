import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import type { MarketIndexQuote } from '../../shared/types';
import { isoDate, type PanoramaFrame } from '../market-pulse/panoramaModel';
import type { PaperVersion } from './PaperLab';
import { amount, pct } from './deskPerformance';

interface LastEvent { at: string; name: string; side: string; action: string; reason: string }
interface Monitor {
  day: string; pnl?: number; at?: string; missed?: number; latest?: LastEvent;
}
interface Snapshot {
  day: string; daySummary?: { pnl: number; at: string } | null;
  executionHealth?: { date: string; days: { date: string; missed: number }[] } | null;
  stockNames?: Record<string, string>;
  points: { at: string; events: { code: string; side: string; action: string; reason: string }[] }[];
}

export function DeskAccounts({ accounts, loading, error, onOpen }: {
  accounts: PaperVersion[]; loading: boolean; error: string; onOpen: (id: number, day?: string) => void;
}) {
  const [snapshots, setSnapshots] = useState<Record<number, Monitor | null>>({});
  const signature = JSON.stringify(accounts.map(v => [v.id, v.book?.last ?? '']));
  useEffect(() => {
    const ctrl = new AbortController();
    const accountsAt: [number, string][] = JSON.parse(signature);
    for (const [id] of accountsAt) {
      api<Snapshot>('/api/quant/paper/versions/' + id, { signal: ctrl.signal }).then(d => {
        if (ctrl.signal.aborted) {
          return;
        }
        const point = d.points.slice().reverse().find(p => p.events.length > 0);
        const event = point?.events[point.events.length - 1];
        const latest = event && point ? { ...event, at: point.at, name: d.stockNames?.[event.code] || '名称待补' } : undefined;
        const missed = d.executionHealth?.days.find(day => day.date === d.day)?.missed;
        setSnapshots(previous => ({ ...previous, [id]: { day: d.day, at: d.daySummary?.at, pnl: d.daySummary?.pnl, missed, latest } }));
      }).catch(() => {
        if (!ctrl.signal.aborted) {
          setSnapshots(previous => ({ ...previous, [id]: null }));
        }
      });
    }
    return () => ctrl.abort();
  }, [signature]);
  const latest = accounts.flatMap(v => {
    const event = snapshots[v.id]?.latest;
    return event ? [{ ...event, id: v.id }] : [];
  }).sort((a, b) => b.at.localeCompare(a.at))[0];
  return <section className="qd-panel qd-monitor"><header className="qd-panel-head"><h4>模拟执行</h4>
    <span className="qd-status">{accounts.length > 0 && <i/>}{loading || error ? '状态待核' : accounts.length + ' 个账户运行中'}</span></header>
    {accounts.length > 0 && <div className="qd-monitor-label"><span>策略 / 最近执行</span><span>当日盈亏 · 元</span></div>}
    <div className="qd-account-list">{accounts.map(v => {
      const d = snapshots[v.id];
      const stamp = d?.at || v.book?.last;
      return <button className="qd-account" key={v.id} onClick={() => onOpen(v.id, d?.day)}>
        <span><b title={v.spec.rule.name}>{v.spec.rule.name}</b><small>#{v.id} · {stamp?.slice(5, 16).replace('T', ' ') ?? '暂无执行记录'}
          {d?.missed != null && d.missed > 0 && <em>漏 {d.missed} 次</em>}</small></span>
        <strong data-sign={Math.sign(d?.pnl ?? 0)}>{amount(d?.pnl ?? null, true)}</strong>
      </button>;
    })}</div>
    {!accounts.length && <p className="qd-empty">{loading ? '正在读取账户…' : error || '暂无运行中的模拟账户'}</p>}
    {latest && <button className="qd-event" onClick={() => onOpen(latest.id, latest.at.slice(0, 10))} title={latest.reason}>
      <small>最近执行记录 · #{latest.id} · {latest.at.slice(5, 16).replace('T', ' ')}</small>
      <b><i/>{latest.action} · {latest.side === 'BUY' ? '买入' : '卖出'} {latest.name}<span>↗</span></b>
      <span>{latest.reason}</span></button>}
    {accounts.some(v => snapshots[v.id] === null) && <p className="qd-empty">部分账户明细暂不可用。</p>}
  </section>;
}

const indices = [['000001', '上证指数'], ['399001', '深证成指'], ['399006', '创业板指']];
function Sparkline({ values }: { values: number[] }) {
  if (values.length < 2) {
    return <span/>;
  }
  const low = Math.min(...values), high = Math.max(...values);
  const points = values.map((n, i) => (i * 69 / (values.length - 1)).toFixed(1) + ',' + (high === low ? 12 : 22 - 20 * (n - low) / (high - low)).toFixed(1));
  return <svg viewBox="0 0 70 24" role="img" aria-label={'最近 ' + values.length + ' 个收盘点走势'}>
    <polyline points={points.join(' ')} fill="none" stroke="currentColor" strokeWidth="1.5"/></svg>;
}

export function DeskMarkets() {
  const [quotes, setQuotes] = useState<MarketIndexQuote[]>([]);
  const [history, setHistory] = useState<PanoramaFrame>();
  const [error, setError] = useState(false);
  const day = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai' }).format(new Date());
  useEffect(() => {
    const ctrl = new AbortController();
    let timer: number;
    async function update() {
      try {
        const data = await api<MarketIndexQuote[]>('/api/market-indices', { signal: ctrl.signal });
        if (!Array.isArray(data)) {
          throw new Error();
        }
        if (!ctrl.signal.aborted) {
          setQuotes(data);
          setError(false);
        }
      } catch {
        if (!ctrl.signal.aborted) {
          setError(true);
        }
      } finally {
        if (!ctrl.signal.aborted) {
          timer = window.setTimeout(update, 60_000);
        }
      }
    }
    void update();
    api<PanoramaFrame[]>('/api/market-pulse/panorama?businessDate=' + day + '&limit=1', { signal: ctrl.signal })
      .then(frames => {
        if (!ctrl.signal.aborted) {
          setHistory(frames[0]);
        }
      }).catch(() => {
        if (!ctrl.signal.aborted) {
          setHistory(undefined);
        }
      });
    return () => { ctrl.abort(); window.clearTimeout(timer); };
  }, [day]);
  return <section className="qd-panel qd-markets"><header className="qd-panel-head"><h4>市场指数</h4><small>近 20 个收盘点</small></header>
    {indices.map(([code, name]) => {
      const q = quotes.find(v => v.code === code);
      const valid = q?.quoteValid && q.qualityStatus !== 'UNAVAILABLE';
      const frame = history?.indices.find(v => v.code.split('.')[0] === code);
      const bars = (frame?.history ?? []).filter(p => typeof p.close === 'number' && p.close > 0).slice(-20);
      const change = valid ? q.changePct : undefined;
      return <div className="qd-index" key={code}><span><b>{name}</b><small>{q?.asOf?.slice(5, 16).replace('T', ' ') ?? '等待报价'}
        {(error || q?.qualityStatus?.startsWith('STALE')) && ' · 缓存'}</small></span>
        <span title={bars.length ? '截至 ' + isoDate(bars[bars.length - 1].businessDate) + ' 收盘' : '历史收盘数据不足'}>
          <Sparkline values={bars.map(p => p.close!)}/></span>
        <span><b>{valid ? amount(q.price ?? null) : '—'}</b><small data-sign={Math.sign(change ?? 0)}>{change == null ? '—' : pct(change / 100)}</small></span>
      </div>;
    })}
    {error && !quotes.length && <p className="qd-empty">指数报价暂不可用</p>}
  </section>;
}
