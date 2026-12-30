import { useEffect, useId, useMemo, useState } from 'react';
import { api } from '../../shared/api/client';
import type { MarketIndexQuote } from '../../shared/types';
import {
  amount as formatTurnover,
  finite,
  isoDate,
  ratio as formatBreadthRatio,
  type PanoramaFrame,
} from '../market-pulse/panoramaModel';
import type { AlphaAccount } from './alphaCatalog';
import type { PaperVersion } from './PaperLab';
import { amount, pct } from './deskPerformance';
import { useAccountMonitors } from './accountMonitors';

export type MonitorSnapshots = ReturnType<typeof useAccountMonitors>;

type FleetFilter = 'ALL' | 'WINNERS' | 'LOSERS' | 'MISSED' | 'ALPHA';

export function DeskAccounts({
  accounts,
  alphaAccounts = [],
  runningTotal,
  snapshots: externalSnapshots,
  loading,
  error,
  onOpen,
  onOpenAlpha,
}: {
  accounts: PaperVersion[];
  alphaAccounts?: AlphaAccount[];
  runningTotal?: number;
  snapshots?: MonitorSnapshots;
  loading: boolean;
  error: string;
  onOpen: (id: number, day?: string) => void;
  onOpenAlpha?: (id: string, day?: string) => void;
}) {
  const internalSnapshots = useAccountMonitors(externalSnapshots ? [] : accounts);
  const snapshots = externalSnapshots ?? internalSnapshots;
  const [filter, setFilter] = useState<FleetFilter>('ALL');

  const runningAlpha = useMemo(
    () => alphaAccounts.filter((item) => item.lifecycle === 'RUNNING' || !item.lifecycle),
    [alphaAccounts],
  );

  const fleetStats = useMemo(() => {
    let totalPnl = 0;
    let measured = 0;
    let winners = 0;
    let losers = 0;
    let flat = 0;
    let missedCount = 0;
    let maxAbsPnl = 1;
    for (const v of accounts) {
      const snap = snapshots[v.id];
      if (snap?.missed != null && snap.missed > 0) {
        missedCount += 1;
      }
      if (snap?.pnl != null && Number.isFinite(snap.pnl)) {
        measured += 1;
        totalPnl += snap.pnl;
        maxAbsPnl = Math.max(maxAbsPnl, Math.abs(snap.pnl));
        if (snap.pnl > 0.005) {
          winners += 1;
        } else if (snap.pnl < -0.005) {
          losers += 1;
        } else {
          flat += 1;
        }
      }
    }
    return { totalPnl, measured, winners, losers, flat, missedCount, maxAbsPnl };
  }, [accounts, snapshots]);

  const recentEvents = useMemo(() => {
    return accounts
      .flatMap((v) => {
        const snap = snapshots[v.id];
        if (!snap?.latest) {
          return [];
        }
        return [{ ...snap.latest, id: v.id, strategy: v.spec.rule.name }];
      })
      .sort((a, b) => b.at.localeCompare(a.at))
      .slice(0, 3);
  }, [accounts, snapshots]);

  const filteredAccounts = useMemo(() => {
    const list = [...accounts];
    if (filter === 'WINNERS') {
      return list
        .filter((v) => (snapshots[v.id]?.pnl ?? 0) > 0.005)
        .sort((a, b) => (snapshots[b.id]?.pnl ?? 0) - (snapshots[a.id]?.pnl ?? 0));
    }
    if (filter === 'LOSERS') {
      return list
        .filter((v) => (snapshots[v.id]?.pnl ?? 0) < -0.005)
        .sort((a, b) => (snapshots[a.id]?.pnl ?? 0) - (snapshots[b.id]?.pnl ?? 0));
    }
    if (filter === 'MISSED') {
      return list
        .filter((v) => (snapshots[v.id]?.missed ?? 0) > 0)
        .sort((a, b) => (snapshots[b.id]?.missed ?? 0) - (snapshots[a.id]?.missed ?? 0));
    }
    return list;
  }, [accounts, snapshots, filter]);

  const totalRunning = runningTotal ?? accounts.length + runningAlpha.length;
  const distDenom = Math.max(1, fleetStats.winners + fleetStats.flat + fleetStats.losers);
  const winPct = (fleetStats.winners / distDenom) * 100;
  const flatPct = (fleetStats.flat / distDenom) * 100;
  const losePct = (fleetStats.losers / distDenom) * 100;

  return (
    <section className="qd-panel qd-monitor" aria-label="模拟执行舰队">
      <header className="qd-panel-head">
        <div className="qd-head-title">
          <span className="qd-kicker">SIMULATION FLEET</span>
          <h4>模拟执行舰队</h4>
        </div>
        <span className="qd-status-pill">
          {totalRunning > 0 && <i aria-hidden="true" />}
          {loading || error ? '状态待核' : `${totalRunning} 户运行中`}
        </span>
      </header>

      {accounts.length > 0 && (
        <div className="qd-fleet-hud">
          <div className="qd-fleet-hud-top">
            <div>
              <small>普通模拟今日合计盈亏</small>
              <strong data-sign={Math.sign(fleetStats.totalPnl)}>
                {fleetStats.measured ? `${amount(fleetStats.totalPnl, true)}` : '—'}
                {fleetStats.measured > 0 && <em>元</em>}
              </strong>
            </div>
            <div className="qd-fleet-split">
              <span className="is-up">盈 {fleetStats.winners}</span>
              <span className="is-flat">平 {fleetStats.flat}</span>
              <span className="is-down">亏 {fleetStats.losers}</span>
            </div>
          </div>
          <div className="qd-fleet-bar" aria-label="盈亏账户分布">
            <span className="is-up" style={{ width: `${winPct}%` }} />
            <span className="is-flat" style={{ width: `${flatPct}%` }} />
            <span className="is-down" style={{ width: `${losePct}%` }} />
          </div>
          <div className="qd-fleet-tabs" role="tablist" aria-label="筛选模拟账户">
            <button
              type="button"
              role="tab"
              aria-selected={filter === 'ALL'}
              onClick={() => setFilter('ALL')}
            >
              全部 <b>{accounts.length}</b>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={filter === 'WINNERS'}
              onClick={() => setFilter('WINNERS')}
            >
              盈利榜 <b>{fleetStats.winners}</b>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={filter === 'LOSERS'}
              onClick={() => setFilter('LOSERS')}
            >
              回撤预警 <b>{fleetStats.losers}</b>
            </button>
            {fleetStats.missedCount > 0 && (
              <button
                type="button"
                role="tab"
                className="is-warn"
                aria-selected={filter === 'MISSED'}
                onClick={() => setFilter('MISSED')}
              >
                待核 <b>{fleetStats.missedCount}</b>
              </button>
            )}
            {runningAlpha.length > 0 && (
              <button
                type="button"
                role="tab"
                aria-selected={filter === 'ALPHA'}
                onClick={() => setFilter('ALPHA')}
              >
                AI 账户 <b>{runningAlpha.length}</b>
              </button>
            )}
          </div>
        </div>
      )}

      {filter !== 'ALPHA' && accounts.length > 0 && (
        <div className="qd-monitor-label">
          <span>策略 / 最近收线</span>
          <span>当日盈亏 · 元</span>
        </div>
      )}

      {filter === 'ALPHA' ? (
        <div className="qd-account-list">
          {runningAlpha.map((acc) => {
            const net = acc.equity - acc.capital;
            const ret = acc.capital > 0 ? net / acc.capital : null;
            return (
              <button
                type="button"
                className="qd-account"
                key={acc.id}
                onClick={() => onOpenAlpha?.(acc.id)}
              >
                <span className="qd-account-main">
                  <span className="qd-account-head">
                    <span className="qd-id-pill is-ai">{acc.strategy}</span>
                    <b title={acc.title}>{acc.title}</b>
                  </span>
                  <small>
                    {acc.management || acc.state} · 持仓 {acc.holdings.length} 只 · 成交 {acc.fills} 笔
                  </small>
                </span>
                <span className="qd-account-pnl">
                  <strong data-sign={Math.sign(net)}>{amount(net, true)}</strong>
                  <small data-sign={Math.sign(net)}>{pct(ret)}</small>
                </span>
              </button>
            );
          })}
          {!runningAlpha.length && <p className="qd-empty">暂无运行中的 AI 研究账户</p>}
        </div>
      ) : (
        <div className="qd-account-list">
          {filteredAccounts.map((v) => {
            const d = snapshots[v.id];
            const stamp = d?.at || v.book?.last;
            const pnl = d?.pnl ?? null;
            const barWidth = pnl != null ? Math.min(100, (Math.abs(pnl) / fleetStats.maxAbsPnl) * 100) : 0;
            return (
              <button type="button" className="qd-account" key={v.id} onClick={() => onOpen(v.id, d?.day)}>
                <span className="qd-account-main">
                  <span className="qd-account-head">
                    <span className="qd-id-pill">#{v.id}</span>
                    <b title={v.spec.rule.name}>{v.spec.rule.name}</b>
                  </span>
                  <small>
                    {stamp?.slice(5, 16).replace('T', ' ') ?? '暂无执行记录'}
                    {d?.fills != null && d.fills > 0 && ` · ${d.fills} 笔`}
                    {d?.missed != null && d.missed > 0 && (
                      <em>
                        {d.healthDay?.slice(5)}{' '}
                        {d.actionMissed === d.missed ? `权益待核 ${d.missed} 次` : `漏 ${d.missed} 次`}
                      </em>
                    )}
                  </small>
                </span>
                <span className="qd-account-pnl">
                  <strong data-sign={Math.sign(pnl ?? 0)}>{amount(pnl, true)}</strong>
                  <span className="qd-pnl-meter" aria-hidden="true">
                    <i data-sign={Math.sign(pnl ?? 0)} style={{ width: `${barWidth}%` }} />
                  </span>
                </span>
              </button>
            );
          })}
          {accounts.length > 0 && filteredAccounts.length === 0 && (
            <p className="qd-empty">当前筛选条件下暂无匹配账户</p>
          )}
        </div>
      )}

      {!accounts.length && (
        <p className="qd-empty">{loading ? '正在读取模拟账户…' : error || '暂无运行中的模拟账户'}</p>
      )}

      {recentEvents.length > 0 && (
        <div className="qd-feed-box">
          <div className="qd-feed-head">
            <span>最新盘中执行流</span>
            <small>实时成交与信号</small>
          </div>
          {recentEvents.map((ev, idx) => (
            <button
              type="button"
              className="qd-event"
              key={`${ev.id}-${ev.at}-${idx}`}
              onClick={() => onOpen(ev.id, ev.at.slice(0, 10))}
              title={ev.reason}
            >
              <div className="qd-event-top">
                <span className={`qd-side-tag ${ev.side === 'BUY' ? 'is-buy' : ev.side === 'SELL' ? 'is-sell' : ''}`}>
                  {ev.side === 'BUY' ? '买入' : ev.side === 'SELL' ? '卖出' : ev.action}
                </span>
                <b>{ev.name}</b>
                <span className="qd-event-meta">
                  #{ev.id} · {ev.at.slice(5, 16).replace('T', ' ')}
                </span>
                <span className="qd-event-arrow">↗</span>
              </div>
              <p>{ev.reason}</p>
            </button>
          ))}
        </div>
      )}

      {accounts.some((v) => snapshots[v.id] === null) && (
        <p className="qd-empty qd-partial-warn">部分账户明细暂不可用。</p>
      )}
    </section>
  );
}

const indices = [
  ['000001', 'SH', '上证指数'],
  ['399001', 'SZ', '深证成指'],
  ['399006', 'SZ', '创业板指'],
] as const;

function Sparkline({ values, sign }: { values: number[]; sign: number }) {
  const gradId = useId();
  if (values.length < 2) {
    return <span className="qd-spark-empty">暂无轨迹</span>;
  }
  const low = Math.min(...values);
  const high = Math.max(...values);
  const span = high - low || 1;
  const coords = values.map((n, i) => ({
    x: (i * 114) / (values.length - 1) + 3,
    y: high === low ? 18 : 30 - (24 * (n - low)) / span,
  }));
  const linePoints = coords.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ');
  const areaPath =
    `M ${coords[0].x.toFixed(1)},34 ` +
    coords.map((p) => `L ${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ') +
    ` L ${coords[coords.length - 1].x.toFixed(1)},34 Z`;
  const last = coords[coords.length - 1];
  const color = sign > 0 ? 'var(--qd-up)' : sign < 0 ? 'var(--qd-down)' : 'var(--qd-ice)';

  return (
    <svg viewBox="0 0 120 36" role="img" aria-label={`最近 ${values.length} 个收盘点走势`}>
      <defs>
        <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={color} stopOpacity="0.34" />
          <stop offset="100%" stopColor={color} stopOpacity="0.0" />
        </linearGradient>
      </defs>
      <path d={areaPath} fill={`url(#${gradId})`} />
      <polyline points={linePoints} fill="none" stroke={color} strokeWidth="1.75" strokeLinejoin="round" strokeLinecap="round" />
      <circle cx={last.x} cy={last.y} r="2.6" fill={color} />
    </svg>
  );
}

export function useDeskMarketPulse() {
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
    api<PanoramaFrame[]>(`/api/market-pulse/panorama?businessDate=${day}&limit=1`, { signal: ctrl.signal })
      .then((frames) => {
        if (!ctrl.signal.aborted && Array.isArray(frames)) {
          setHistory(frames[0]);
        }
      })
      .catch(() => {
        if (!ctrl.signal.aborted) {
          setHistory(undefined);
        }
      });
    return () => {
      ctrl.abort();
      window.clearTimeout(timer);
    };
  }, [day]);

  return { quotes, history, error };
}

export function DeskMarkets({
  pulse,
  onOpenMarkets,
}: {
  pulse?: ReturnType<typeof useDeskMarketPulse>;
  onOpenMarkets?: () => void;
}) {
  const internalPulse = useDeskMarketPulse();
  const { quotes, history, error } = pulse ?? internalPulse;

  const topSectors = useMemo(() => {
    const list = (history?.sectors ?? []).filter((s) => finite(s.return5d) || finite(s.return1d));
    if (!list.length) {
      return [];
    }
    return [...list]
      .sort((a, b) => (b.return5d ?? b.return1d ?? 0) - (a.return5d ?? a.return1d ?? 0))
      .slice(0, 3);
  }, [history]);

  return (
    <section className="qd-market-ribbon" aria-label="市场指数与宽度态势">
      {indices.map(([code, market, name]) => {
        const q = quotes.find((v) => v.code === code);
        const valid = q?.quoteValid && q.qualityStatus !== 'UNAVAILABLE';
        const frame = history?.indices?.find((v) => v.code.split('.')[0] === code);
        const bars = (frame?.history ?? []).filter((p) => typeof p.close === 'number' && p.close > 0).slice(-20);
        const change = valid ? q.changePct : undefined;
        const sign = Math.sign(change ?? 0);
        const trendSign =
          sign !== 0
            ? sign
            : bars.length >= 2
              ? Math.sign(bars[bars.length - 1].close! - bars[0].close!)
              : 0;
        return (
          <article className="qd-index-card" key={code} data-sign={sign}>
            <div className="qd-index-top">
              <div>
                <span className="qd-index-code">
                  {code}.{market}
                </span>
                <strong>{name}</strong>
              </div>
              <span className="qd-index-change" data-sign={sign}>
                {change == null ? '—' : pct(change / 100)}
              </span>
            </div>
            <div className="qd-index-body">
              <div className="qd-index-price">
                <b>{valid ? amount(q.price ?? null) : '—'}</b>
                <small>
                  {q?.asOf?.slice(5, 16).replace('T', ' ') ?? (error ? '报价暂不可用' : '等待报价')}
                  {(error || q?.qualityStatus?.startsWith('STALE')) && ' · 缓存'}
                </small>
              </div>
              <div
                className="qd-index-spark"
                title={bars.length ? `近 20 日收盘 · 截至 ${isoDate(bars[bars.length - 1].businessDate)}` : '历史收盘数据不足'}
              >
                <Sparkline values={bars.map((p) => p.close!)} sign={trendSign} />
              </div>
            </div>
          </article>
        );
      })}

      <article className="qd-index-card qd-breadth-card">
        <div className="qd-index-top">
          <div>
            <span className="qd-index-code">MARKET PULSE</span>
            <strong>{topSectors.length ? '行业强弱与广度' : '市场广度与量能'}</strong>
          </div>
          {onOpenMarkets && (
            <button type="button" className="qd-mini-link" onClick={onOpenMarkets}>
              行情终端 ↗
            </button>
          )}
        </div>
        {topSectors.length > 0 ? (
          <div className="qd-sector-list">
            {topSectors.map((sec) => {
              const ret = finite(sec.return5d) ? sec.return5d : sec.return1d;
              const s = Math.sign(ret ?? 0);
              return (
                <div className="qd-sector-row" key={sec.sectorCode || sec.sectorName}>
                  <span title={sec.sectorName}>{sec.sectorName}</span>
                  <b data-sign={s}>{ret != null ? `${ret > 0 ? '+' : ''}${ret.toFixed(2)}%` : '—'}</b>
                </div>
              );
            })}
          </div>
        ) : (
          <div className="qd-breadth-metrics">
            <div>
              <small>上涨占比</small>
              <b>{formatBreadthRatio(history?.advanceRatio)}</b>
            </div>
            <div>
              <small>MA20 宽度</small>
              <b>{formatBreadthRatio(history?.ma20Ratio)}</b>
            </div>
            <div>
              <small>两市成交</small>
              <b>{formatTurnover(history?.totalAmount)}</b>
            </div>
          </div>
        )}
      </article>
    </section>
  );
}
