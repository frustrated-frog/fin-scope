import { useEffect, useMemo, useState, type CSSProperties } from 'react';
import { api } from '../../shared/api/client';
import {
  MA_CONFIG,
  computeCorrelationMatrix,
  computeLeaderboard,
  computeMarketRegime,
  computeMovingAverages,
  computeRangePosition,
  computeTelemetry,
  recentLedgerRows,
  type MaKey
} from './analytics';
import { IntradayChart } from './IntradayChart';
import { MarketChart } from './MarketChart';
import { StockPicker } from './StockPicker';
import { chartLines, core, dailyCandles, price, signed, stamp, stock, type Instrument, type Snapshot } from './markets';
import './globalMarkets.css';

const WATCHLIST_KEY = 'finscope.global-markets.watchlist.v1';
const RIBBON_IDS = ['SPX', 'IXIC', 'HSI', 'XAU', 'BTC'] as const;
const CORR_IDS = ['SPX', 'IXIC', 'HSI', 'HSTECH', 'XAU', 'BTC', 'ETH'] as const;
const MA_KEYS: MaKey[] = ['ma5', 'ma20', 'ma60'];
const compactNumber = new Intl.NumberFormat('zh-CN', { notation: 'compact', maximumFractionDigits: 1 });

function loadSaved(): Instrument[] {
  try {
    const rows: unknown = JSON.parse(localStorage.getItem(WATCHLIST_KEY) ?? '[]');
    if (!Array.isArray(rows)) {
      return [];
    }
    return rows
      .filter((r) => r && typeof r.name === 'string' && typeof r.ticker === 'string' && /^[A-Z]{1,6}(-[A-Z])?$/.test(r.ticker))
      .map((r) => stock(r.ticker, r.name));
  } catch {
    return [];
  }
}

function Spark({ values, className = 'gm-spark' }: { values: number[]; className?: string }) {
  if (values.length < 2) {
    return null;
  }
  const min = Math.min(...values);
  const range = Math.max(...values) - min || 1;
  const pts = values.map((v, i) => `${(i * 68 / (values.length - 1)).toFixed(1)},${(22 - (v - min) * 20 / range).toFixed(1)}`).join(' ');
  return (
    <svg className={className} viewBox="0 0 68 24" aria-hidden="true">
      <polyline points={pts} fill="none" stroke="currentColor" strokeWidth="1.55" strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}

function formatClock(zone: string, now: Date) {
  return new Intl.DateTimeFormat('zh-CN', {
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
    timeZone: zone
  }).format(now);
}

function correlationColor(r: number | null): string {
  if (r === null) {
    return 'rgba(120, 148, 176, 0.08)';
  }
  const clamped = Math.max(-1, Math.min(1, r));
  if (clamped >= 0) {
    const alpha = 0.1 + clamped * 0.46;
    return `rgba(255, 133, 129, ${alpha.toFixed(3)})`;
  }
  const alpha = 0.1 + Math.abs(clamped) * 0.46;
  return `rgba(89, 211, 172, ${alpha.toFixed(3)})`;
}

function shortAssetLabel(asset: Instrument): string {
  if (asset.id === 'SPX') { return 'SPX'; }
  if (asset.id === 'DJI') { return 'DJI'; }
  if (asset.id === 'IXIC') { return 'IXIC'; }
  if (asset.id === 'HSI') { return 'HSI'; }
  if (asset.id === 'HSTECH') { return 'HSTECH'; }
  if (asset.id === 'HSCEI') { return 'HSCEI'; }
  if (asset.id === 'XAU') { return 'XAU'; }
  if (asset.id === 'BTC') { return 'BTC'; }
  if (asset.id === 'ETH') { return 'ETH'; }
  return asset.ticker;
}

export function GlobalMarketsView({
  initialMarket = 'SPX',
  refreshRevision = 0
}: {
  initialMarket?: string;
  refreshRevision?: number;
}) {
  const [saved, setSaved] = useState(loadSaved);
  const assets = useMemo(() => [...core, ...saved], [saved]);
  const [selected, setSelected] = useState(initialMarket);
  const [mode, setMode] = useState<'day' | 'compare' | 'intraday'>('day');
  const compare = mode === 'compare';
  const [basket, setBasket] = useState(['SPX', 'XAU', 'BTC']);
  const [days, setDays] = useState(180);
  const [activeMas, setActiveMas] = useState<MaKey[]>(['ma5', 'ma20']);
  const [showLedger, setShowLedger] = useState(false);
  const [quotes, setQuotes] = useState<Record<string, Snapshot>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [revision, refresh] = useState(0);
  const [loading, setLoading] = useState(false);
  const [saveError, setSaveError] = useState('');
  const [now, setNow] = useState(() => new Date());

  useEffect(() => {
    const id = window.setInterval(() => setNow(new Date()), 30000);
    return () => window.clearInterval(id);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    Promise.all(
      assets.map(async (a) => {
        try {
          const quote = await api<Snapshot>(`/api/global-markets/${a.id}`, { signal: controller.signal });
          if (!controller.signal.aborted) {
            setQuotes((prev) => ({ ...prev, [a.id]: quote }));
            setErrors((prev) => ({ ...prev, [a.id]: '' }));
          }
        } catch (e) {
          if (!controller.signal.aborted) {
            setErrors((prev) => ({ ...prev, [a.id]: e instanceof Error ? e.message : '读取失败' }));
          }
        }
      })
    ).finally(() => {
      if (!controller.signal.aborted) {
        setLoading(false);
      }
    });
    const timer = window.setTimeout(() => refresh((r) => r + 1), 120000);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [assets, revision, refreshRevision]);

  const asset = assets.find((a) => a.id === selected) ?? core[0];
  const q = quotes[asset.id];
  const series = q?.series;
  const pct = series && series.reference > 0 ? ((series.price / series.reference) - 1) * 100 : undefined;
  const plotted = compare ? assets.filter((a) => basket.includes(a.id)) : [asset];
  const lines = useMemo(
    () => (compare ? chartLines(assets.filter((a) => basket.includes(a.id)), quotes, days, true) : []),
    [assets, basket, quotes, days, compare]
  );
  const candles = useMemo(() => (mode === 'day' ? dailyCandles(q, days) : []), [q, days, mode]);
  const movingAverages = useMemo(
    () => (mode === 'day' ? computeMovingAverages(q, candles.map((c) => c.day), activeMas) : undefined),
    [q, candles, activeMas, mode]
  );
  const telemetry = useMemo(() => computeTelemetry(q, asset, days), [q, asset, days]);
  const rangePos = useMemo(() => computeRangePosition(q, 250), [q]);
  const regime = useMemo(() => computeMarketRegime(quotes), [quotes]);
  const leaderboard = useMemo(() => computeLeaderboard(assets, quotes, days), [assets, quotes, days]);
  const corrAssets = useMemo(() => core.filter((a) => (CORR_IDS as readonly string[]).includes(a.id)), []);
  const correlation = useMemo(() => computeCorrelationMatrix(corrAssets, quotes, days), [corrAssets, quotes, days]);
  const ledgerRows = useMemo(() => recentLedgerRows(candles, 10), [candles]);
  const maxAbsReturn = useMemo(
    () => Math.max(0.5, ...leaderboard.map((row) => Math.abs(row.returnPct))),
    [leaderboard]
  );

  const activity = asset.group === '港股指数'
    ? { field: 'turnover' as const, unit: '港元' }
    : { field: 'volume' as const, unit: asset.group === '加密货币' ? asset.id : asset.id === 'XAU' ? '' : '股' };

  const compareStartDay = lines[0]?.points[0]?.day;

  function persist(next: Instrument[]) {
    try {
      localStorage.setItem(WATCHLIST_KEY, JSON.stringify(next));
      setSaveError('');
    } catch {
      setSaveError('浏览器无法保存自选，本次会话仍可使用。');
    }
    setSaved(next);
  }

  async function add(a: Instrument) {
    if (!saved.some((item) => item.id === a.id)) {
      const quote = await api<Snapshot>(`/api/global-markets/${a.id}`);
      setQuotes((prev) => ({ ...prev, [a.id]: quote }));
      persist([...saved, a]);
    }
    setSelected(a.id);
    if (compare) {
      setMode('day');
    }
  }

  function selectAsset(id: string) {
    setSelected(id);
    if (compare) {
      setMode('day');
    }
  }

  function toggleMa(key: MaKey) {
    setActiveMas((prev) => (prev.includes(key) ? prev.filter((item) => item !== key) : [...prev, key]));
  }

  const groups = useMemo(() => Array.from(new Set(assets.map((a) => a.group))), [assets]);
  const loadedCount = core.filter((a) => Boolean(quotes[a.id])).length;

  return (
    <section className="gm" aria-label="全球行情" style={{ '--gm-accent': asset.color } as CSSProperties}>
      {/* Global Macro Pulse Ribbon */}
      <div className="gm-ribbon" aria-label="全球宏观态势">
        <div className="gm-ribbon-tickers">
          {RIBBON_IDS.map((id) => {
            const item = core.find((a) => a.id === id);
            if (!item) {
              return null;
            }
            const snap = quotes[id]?.series;
            const change = snap && snap.reference > 0 ? ((snap.price / snap.reference) - 1) * 100 : undefined;
            const isSelected = asset.id === id;
            return (
              <button
                key={id}
                type="button"
                className={`gm-ribbon-pill${isSelected ? ' is-selected' : ''}`}
                style={{ '--gm-accent': item.color } as CSSProperties}
                aria-label={`快速定位 ${item.ticker}`}
                onClick={() => selectAsset(id)}
              >
                <div className="gm-ribbon-pill-top">
                  <span className="gm-ribbon-name">
                    <i style={{ background: item.color }} aria-hidden="true" />
                    {shortAssetLabel(item)}
                  </span>
                  <span className={`gm-ribbon-pct${change === undefined ? '' : change >= 0 ? ' gm-up' : ' gm-down'}`}>
                    {change !== undefined ? `${signed(change)}%` : '—'}
                  </span>
                </div>
                <div className="gm-ribbon-pill-bottom">
                  <strong>{snap ? price(snap.price) : '—'}</strong>
                  {snap && <Spark values={Object.values(snap.closes).slice(-14)} className="gm-ribbon-spark" />}
                </div>
              </button>
            );
          })}
        </div>

        <div className="gm-ribbon-meta">
          <div className={`gm-regime is-${regime.tone}`} title="基于当前核心风险资产与黄金日变动汇总">
            <span className="gm-regime-dot" aria-hidden="true" />
            <div>
              <strong>{regime.label}</strong>
              <small>{regime.summary}</small>
            </div>
          </div>

          <div className="gm-clocks" aria-label="全球市场时间">
            <div><span>北京</span><b>{formatClock('Asia/Shanghai', now)}</b></div>
            <div><span>纽约</span><b>{formatClock('America/New_York', now)}</b></div>
            <div><span>香港</span><b>{formatClock('Asia/Hong_Kong', now)}</b></div>
          </div>

          <button
            type="button"
            className="gm-refresh"
            onClick={() => refresh((r) => r + 1)}
            disabled={loading}
            aria-label="刷新全球行情"
          >
            <span className={loading ? 'gm-spin' : ''} aria-hidden="true">↻</span>
            {loading ? '同步中' : '刷新'}
          </button>
        </div>
      </div>

      <div className="gm-shell">
        {/* Left Asset Directory Rail */}
        <aside className="gm-rail">
          <header className="gm-rail-head">
            <div>
              <h3>市场一览</h3>
              <small>核心 {loadedCount}/{core.length} · 自选 {saved.length}</small>
            </div>
          </header>

          <div className="gm-rail-scroll">
            {groups.map((group) => {
              const groupAssets = assets.filter((a) => a.group === group);
              const validChanges = groupAssets
                .map((a) => {
                  const s = quotes[a.id]?.series;
                  return s && s.reference > 0 ? ((s.price / s.reference) - 1) * 100 : null;
                })
                .filter((v): v is number => v !== null);
              const avgChange = validChanges.length
                ? validChanges.reduce((sum, v) => sum + v, 0) / validChanges.length
                : null;

              return (
                <section className="gm-group" key={group}>
                  <div className="gm-group-head">
                    <h4>{group}</h4>
                    {avgChange !== null && (
                      <small className={avgChange >= 0 ? 'gm-up' : 'gm-down'}>
                        均 {signed(avgChange)}%
                      </small>
                    )}
                  </div>
                  {groupAssets.map((a) => {
                    const s = quotes[a.id]?.series;
                    const change = s && s.reference > 0 ? ((s.price / s.reference) - 1) * 100 : undefined;
                    const isStale = Boolean(quotes[a.id]?.fallback || (errors[a.id] && quotes[a.id]));
                    return (
                      <button
                        key={a.id}
                        type="button"
                        aria-pressed={a.id === asset.id}
                        className="gm-item"
                        style={{ '--gm-accent': a.color } as CSSProperties}
                        onClick={() => selectAsset(a.id)}
                      >
                        <span className="gm-item-name">
                          <b>{a.name}</b>
                          <small>
                            {a.ticker}
                            {isStale && ' · 缓存'}
                          </small>
                        </span>
                        {s && <Spark values={Object.values(s.closes).slice(-20)} />}
                        <span className="gm-item-quote">
                          <b>{s ? price(s.price) : '—'}</b>
                          <small className={`gm-pct-badge${change === undefined ? '' : change >= 0 ? ' gm-up' : ' gm-down'}`}>
                            {change !== undefined ? `${signed(change)}%` : errors[a.id] ? '暂不可用' : '读取中'}
                          </small>
                        </span>
                      </button>
                    );
                  })}
                </section>
              );
            })}
          </div>

          <div className="gm-rail-foot">
            <StockPicker onAdd={add} />
            {saveError && <small className="gm-save-error" role="alert">{saveError}</small>}
          </div>
        </aside>

        {/* Main Analytical Workspace */}
        <article className="gm-main">
          {/* Asset Hero Header */}
          <header className="gm-summary">
            <div className="gm-summary-left">
              <div className="gm-ticker-row">
                <div className="gm-ticker"><i aria-hidden="true" />{asset.ticker}</div>
                <span className="gm-group-tag">{asset.group}</span>
                {series && <b className="gm-status-pill">{series.marketStatus ?? '最近报价'}</b>}
                {asset.group === '美股自选' && (
                  <button
                    type="button"
                    className="gm-remove"
                    onClick={() => {
                      persist(saved.filter((a) => a.id !== asset.id));
                      setSelected('SPX');
                      setBasket((b) => b.filter((id) => id !== asset.id));
                    }}
                  >
                    移出自选
                  </button>
                )}
              </div>

              <h2>{asset.name}</h2>

              <div className="gm-price-row">
                <div className="gm-price">
                  {series ? price(series.price) : '—'} <small>{asset.unit}</small>
                </div>
                {series && pct !== undefined && (
                  <div className={`gm-delta-pill${series.price >= series.reference ? ' gm-up' : ' gm-down'}`}>
                    <strong>{signed(series.price - series.reference)}</strong>
                    <span>{signed(pct)}%</span>
                  </div>
                )}
              </div>

              <div className="gm-provenance">
                <span>
                  {asset.group === '加密货币' ? '近 24 小时' : asset.id === 'XAU' ? '较报价源参考价' : '较前收盘'}
                  {series ? ` · ${price(series.reference)}` : ''}
                </span>
                {series && (
                  <>
                    <i className="gm-sep" aria-hidden="true">·</i>
                    <span>{series.source}</span>
                    <i className="gm-sep" aria-hidden="true">·</i>
                    <time>报价 {stamp(series.asOf)} 北京时间</time>
                  </>
                )}
                {(q?.fallback || (errors[asset.id] && q)) && <em>刷新失败，显示上次快照</em>}
                {!series && errors[asset.id] && <span role="alert">{errors[asset.id]}</span>}
              </div>
            </div>

            {rangePos && (
              <div className="gm-range-gauge" aria-label="区间价格分位">
                <div className="gm-range-head">
                  <span>{rangePos.sampleCount} 期价格位置</span>
                  <strong>{rangePos.percentile.toFixed(0)}% 分位</strong>
                </div>
                <div className="gm-range-track">
                  <div className="gm-range-fill" style={{ width: `${rangePos.percentile}%` }} />
                  <span className="gm-range-pin" style={{ left: `${rangePos.percentile}%` }} aria-hidden="true" />
                </div>
                <div className="gm-range-bounds">
                  <div>
                    <small>低点 · {rangePos.lowDay.slice(5)}</small>
                    <b>{price(rangePos.low)}</b>
                  </div>
                  <div className="is-right">
                    <small>高点 · {rangePos.highDay.slice(5)}</small>
                    <b>{price(rangePos.high)}</b>
                  </div>
                </div>
              </div>
            )}
          </header>

          {/* 6-Cell Multi-Horizon Telemetry Strip */}
          <div className="gm-telemetry" aria-label="关键统计指标">
            {telemetry.map((m) => (
              <div key={m.id} className="gm-telemetry-cell">
                <span className="gm-telemetry-label">{m.label}</span>
                <strong className={m.tone === 'up' ? 'gm-up' : m.tone === 'down' ? 'gm-down' : ''}>
                  {m.value === null ? '—' : `${m.id === 'amp' || m.id === 'vol' ? m.value.toFixed(2) : signed(m.value)}${m.unit}`}
                </strong>
                <small>{m.note}</small>
              </div>
            ))}
          </div>

          {/* Primary Chart Console */}
          <section className="gm-chart-card">
            <div className="gm-chart-head">
              <div className="gm-modes" aria-label="图表模式">
                <button type="button" aria-pressed={mode === 'intraday'} onClick={() => setMode('intraday')}>分时</button>
                <button type="button" aria-pressed={mode === 'day'} onClick={() => setMode('day')}>日 K 线</button>
                <button
                  type="button"
                  aria-pressed={compare}
                  onClick={() => {
                    if (!compare) {
                      setBasket([...new Set([asset.id, 'SPX', 'XAU', 'BTC'])]);
                    }
                    setMode('compare');
                  }}
                >
                  跨市场对比
                </button>
              </div>

              <div className="gm-chart-tools">
                {mode === 'day' && (
                  <div className="gm-ma-toggles" aria-label="均线叠加">
                    {MA_KEYS.map((key) => {
                      const on = activeMas.includes(key);
                      return (
                        <button
                          key={key}
                          type="button"
                          aria-pressed={on}
                          onClick={() => toggleMa(key)}
                        >
                          <i style={{ background: MA_CONFIG[key].color }} aria-hidden="true" />
                          {MA_CONFIG[key].label}
                        </button>
                      );
                    })}
                  </div>
                )}
                {mode !== 'intraday' && (
                  <div className="gm-periods" aria-label="显示区间">
                    {[7, 30, 90, 180].map((d) => (
                      <button type="button" aria-pressed={days === d} key={d} onClick={() => setDays(d)}>
                        {d} 天
                      </button>
                    ))}
                  </div>
                )}
              </div>
            </div>

            {compare && (
              <div className="gm-basket-wrap">
                <div className="gm-basket">
                  {assets.map((a, i) => {
                    const line = lines.find((l) => l.asset.id === a.id);
                    const finalPct = line?.points.length ? line.points[line.points.length - 1].value : undefined;
                    const chipLabel = a.group === '美股指数' ? ['标普', '道指', '纳指'][i] : a.name;
                    return (
                      <button
                        key={a.id}
                        type="button"
                        aria-label={chipLabel}
                        aria-pressed={basket.includes(a.id)}
                        disabled={basket.length === 1 && basket[0] === a.id}
                        onClick={() => setBasket((b) => (b.includes(a.id) ? b.filter((id) => id !== a.id) : [...b, a.id]))}
                      >
                        <i style={{ background: a.color }} aria-hidden="true" />
                        <span>{chipLabel}</span>
                        {finalPct !== undefined && (
                          <small aria-hidden="true" className={finalPct >= 0 ? 'gm-up' : 'gm-down'}>{signed(finalPct)}%</small>
                        )}
                      </button>
                    );
                  })}
                </div>
                {compareStartDay && (
                  <span className="gm-basket-base">共同基准日 {compareStartDay}（= 0.00%）</span>
                )}
              </div>
            )}

            {compare && plotted.some((a) => !quotes[a.id]) && (
              <p className="gm-note" role="status">
                等待行情 · {plotted.filter((a) => !quotes[a.id]).map((a) => a.name).join('、')}
                {plotted.some((a) => errors[a.id]) ? '（部分数据暂不可用）' : ''}
              </p>
            )}

            {mode === 'intraday' ? (
              <IntradayChart key={asset.id} asset={asset} revision={revision + refreshRevision} />
            ) : (
              <>
                {lines.length || candles.length ? (
                  <MarketChart
                    key={`${asset.id}-${mode}-${days}`}
                    lines={lines}
                    candles={candles}
                    percent={compare}
                    activity={mode === 'day' ? activity : undefined}
                    movingAverages={movingAverages}
                  />
                ) : (
                  <p className="gm-nochart">
                    {loading ? '正在读取历史日线…' : compare ? '当前区间暂无可用日线' : '当前区间暂无完整开高低收数据'}
                  </p>
                )}

                {mode === 'day' && candles.length > 0 && (
                  <div className="gm-ledger-section">
                    <button
                      type="button"
                      className="gm-ledger-toggle"
                      aria-expanded={showLedger}
                      onClick={() => setShowLedger((v) => !v)}
                    >
                      <span>{showLedger ? '收起' : '展开'}近 {ledgerRows.length} 个交易日明细</span>
                      <span aria-hidden="true">{showLedger ? '▴' : '▾'}</span>
                    </button>
                    {showLedger && (
                      <div className="gm-ledger-scroll">
                        <table className="gm-ledger-table">
                          <thead>
                            <tr>
                              <th>日期</th>
                              <th>开盘</th>
                              <th>最高</th>
                              <th>最低</th>
                              <th>收盘</th>
                              <th>涨跌幅</th>
                              <th>振幅</th>
                              <th>{activity.field === 'turnover' ? '成交额' : '成交量'}</th>
                            </tr>
                          </thead>
                          <tbody>
                            {ledgerRows.map(({ candle, changePct, amplitudePct }) => {
                              const actVal = candle[activity.field];
                              return (
                                <tr key={candle.day}>
                                  <td className="is-date">{candle.day.slice(5)}</td>
                                  <td>{price(candle.open)}</td>
                                  <td className="gm-up">{price(candle.high)}</td>
                                  <td className="gm-down">{price(candle.low)}</td>
                                  <td className="is-strong">{price(candle.close)}</td>
                                  <td className={changePct === null ? '' : changePct >= 0 ? 'gm-up' : 'gm-down'}>
                                    {changePct === null ? '—' : `${signed(changePct)}%`}
                                  </td>
                                  <td>{amplitudePct === null ? '—' : `${amplitudePct.toFixed(2)}%`}</td>
                                  <td>{actVal == null ? '—' : compactNumber.format(actVal)}</td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                )}

                <footer className="gm-foot">
                  {compare
                    ? '从首个共同日期的收盘价起算。港股和美股按各自交易日、加密货币按 UTC 日线对齐。'
                    : asset.id === 'XAU'
                      ? '日 K 线取自伦敦金历史行情，顶部涨跌使用报价源随行情提供的参考价。'
                      : asset.group === '加密货币'
                        ? '日 K 线按 UTC 零点切分，顶部涨跌使用滚动 24 小时参考价。'
                        : '日 K 线显示已结束交易日。'}
                </footer>
              </>
            )}
          </section>

          {/* Cross-Asset Intelligence Deck */}
          <div className="gm-intel-deck">
            <section className="gm-deck-card" aria-label="跨市场区间动量排行">
              <header className="gm-deck-head">
                <div>
                  <h4>跨市场动量对比</h4>
                  <small>近 {days} 天各市场自身交易日累计涨跌</small>
                </div>
                <span className="gm-deck-tag">{leaderboard.length} 项</span>
              </header>
              {leaderboard.length ? (
                <div className="gm-leaderboard">
                  {leaderboard.map((row, idx) => {
                    const widthPct = Math.max(4, Math.min(100, (Math.abs(row.returnPct) / maxAbsReturn) * 100));
                    const isUp = row.returnPct >= 0;
                    const isActive = row.asset.id === asset.id;
                    return (
                      <button
                        key={row.asset.id}
                        type="button"
                        className={`gm-lb-row${isActive ? ' is-active' : ''}`}
                        aria-label={`查看动量排行 ${row.asset.ticker}`}
                        onClick={() => selectAsset(row.asset.id)}
                      >
                        <span className="gm-lb-rank">{String(idx + 1).padStart(2, '0')}</span>
                        <span className="gm-lb-name">
                          <i style={{ background: row.asset.color }} aria-hidden="true" />
                          <b>{row.asset.name}</b>
                          <small>{row.startDay.slice(5)} 起</small>
                        </span>
                        <span className="gm-lb-bar-wrap" aria-hidden="true">
                          <span className="gm-lb-bar-half is-neg">
                            {!isUp && <span className="gm-lb-bar is-down" style={{ width: `${widthPct}%` }} />}
                          </span>
                          <span className="gm-lb-axis" />
                          <span className="gm-lb-bar-half is-pos">
                            {isUp && <span className="gm-lb-bar is-up" style={{ width: `${widthPct}%` }} />}
                          </span>
                        </span>
                        <strong className={isUp ? 'gm-up' : 'gm-down'}>{signed(row.returnPct)}%</strong>
                      </button>
                    );
                  })}
                </div>
              ) : (
                <p className="gm-deck-empty">等待市场日线同步后生成排行</p>
              )}
            </section>

            <section className="gm-deck-card" aria-label="跨市场日收益相关性矩阵">
              <header className="gm-deck-head">
                <div>
                  <h4>日收益相关性矩阵</h4>
                  <small>共同交易日 Pearson r · 样本不足 10 天标为 —</small>
                </div>
                <span className="gm-deck-tag">r ∈ [-1, 1]</span>
              </header>
              {correlation.assets.length >= 2 ? (
                <div className="gm-corr-wrap">
                  <table className="gm-corr-table">
                    <thead>
                      <tr>
                        <th aria-label="资产" />
                        {correlation.assets.map((col) => (
                          <th key={col.id} title={col.name}>{shortAssetLabel(col)}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {correlation.assets.map((row) => (
                        <tr key={row.id}>
                          <th title={row.name}>{shortAssetLabel(row)}</th>
                          {correlation.assets.map((col) => {
                            const cell = correlation.matrix[row.id]?.[col.id];
                            const r = cell?.r ?? null;
                            const isDiag = row.id === col.id;
                            return (
                              <td
                                key={col.id}
                                className={isDiag ? 'is-diag' : r === null ? 'is-empty' : ''}
                                style={{ background: isDiag ? undefined : correlationColor(r) }}
                                title={`${row.name} vs ${col.name}：${r === null ? '样本不足' : 'r = ' + r.toFixed(2)}（共同 ${cell?.sampleCount ?? 0} 个交易日）`}
                              >
                                {isDiag ? '1.00' : r === null ? '—' : r.toFixed(2)}
                              </td>
                            );
                          })}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  <div className="gm-corr-legend">
                    <span className="is-neg">负相关 (-1)</span>
                    <i className="gm-corr-gradient" aria-hidden="true" />
                    <span className="is-pos">正相关 (+1)</span>
                  </div>
                </div>
              ) : (
                <p className="gm-deck-empty">当前窗口共同样本不足，切换至 30 / 90 / 180 天可查看相关性。</p>
              )}
            </section>
          </div>
        </article>
      </div>
    </section>
  );
}
