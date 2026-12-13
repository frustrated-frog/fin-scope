import { useEffect, useMemo, useState } from 'react';

import { api } from '../../shared/api/client';
import type { View, WatchlistItem } from '../../shared/types';
import { core, price, stamp, type Snapshot } from '../globalMarkets/markets';
import type { MarketPulseWorkspace, SectorRotation } from '../market-pulse/marketPulseTypes';
import type { StockDiscoveryLatest } from '../strategy/quantTypes';
import './DashboardIntelligenceDeck.css';

type Props = {
  refreshRevision?: number;
  onChangeView: (view: View, marketId?: string, date?: string) => void;
};

type CrossAssetQuote = {
  id: string;
  name: string;
  ticker: string;
  group: string;
  color: string;
  value?: number;
  pct?: number;
  points: number[];
  time?: string;
  status?: string;
};

const CROSS_ASSETS = core.filter((asset) => asset.id === 'XAU' || asset.id === 'BTC' || asset.id === 'ETH');

const STAGE_LABELS: Record<string, string> = {
  RISK_ON: '放量进攻',
  HIGH_LEVEL_DIVERGENCE: '高位分歧',
  SELL_OFF: '风险释放',
  POST_SELL_OFF_REPAIR: '急跌后修复',
  RANGE_ROTATION: '震荡轮动',
  INSUFFICIENT_DATA: '数据不足'
};

const STATE_LABELS: Record<string, string> = {
  UPTREND: '上行',
  RANGE: '震荡',
  DOWNTREND: '下行',
  EXPANDING: '放量',
  NORMAL: '常态',
  SHRINKING: '缩量',
  HIGH: '偏高',
  NEUTRAL: '中性',
  LOW: '偏低',
  FAST: '快速',
  SLOW: '缓慢'
};

function formatSignedPct(value?: number, sourceIsRatio = false) {
  if (value == null || !Number.isFinite(value)) {
    return '—';
  }
  const pctValue = sourceIsRatio ? value * 100 : value;
  return `${pctValue > 0 ? '+' : ''}${pctValue.toFixed(2)}%`;
}

function formatRatio(value?: number) {
  if (value == null || !Number.isFinite(value)) {
    return '—';
  }
  return `${(value * 100).toFixed(1)}%`;
}

function formatTrillion(value?: number) {
  if (value == null || !Number.isFinite(value)) {
    return '—';
  }
  return `${(value / 1_000_000_000_000).toFixed(2)} 万亿`;
}

function signAttr(value?: number) {
  if (value == null || !Number.isFinite(value) || value === 0) {
    return undefined;
  }
  return value > 0 ? '1' : '-1';
}

function sparklineGeometry(points: number[]) {
  if (points.length < 2) {
    return null;
  }
  const min = Math.min(...points);
  const max = Math.max(...points);
  const span = max - min || 1;
  const width = 104;
  const height = 28;
  const coords = points.map((val, idx) => {
    const x = (idx / (points.length - 1)) * width;
    const y = height - 3 - ((val - min) / span) * (height - 6);
    return { x, y };
  });
  const line = coords.map((pt, idx) => `${idx === 0 ? 'M' : 'L'} ${pt.x.toFixed(1)} ${pt.y.toFixed(1)}`).join(' ');
  const area = `${line} L ${width} ${height} L 0 ${height} Z`;
  const last = coords[coords.length - 1];
  return { line, area, last };
}

function Sparkline({ points, color, id }: { points: number[]; color: string; id: string }) {
  const geom = sparklineGeometry(points);
  if (!geom) {
    return <div className="di-sparkline-empty" aria-hidden="true" />;
  }
  const gradId = `di-spark-${id}`;
  return (
    <svg className="di-sparkline" viewBox="0 0 104 28" aria-hidden="true">
      <defs>
        <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={color} stopOpacity="0.32" />
          <stop offset="100%" stopColor={color} stopOpacity="0" />
        </linearGradient>
      </defs>
      <path d={geom.area} fill={`url(#${gradId})`} />
      <path d={geom.line} fill="none" stroke={color} strokeWidth="1.6" strokeLinejoin="round" strokeLinecap="round" />
      <circle cx={geom.last.x} cy={geom.last.y} r="2.2" fill={color} />
    </svg>
  );
}

export function DashboardIntelligenceDeck({ refreshRevision = 0, onChangeView }: Props) {
  const [crossAssets, setCrossAssets] = useState<Record<string, CrossAssetQuote>>({});
  const [pulse, setPulse] = useState<MarketPulseWorkspace | null>(null);
  const [pulseLoaded, setPulseLoaded] = useState(false);
  const [watchlist, setWatchlist] = useState<WatchlistItem[]>([]);
  const [watchlistLoaded, setWatchlistLoaded] = useState(false);
  const [discovery, setDiscovery] = useState<StockDiscoveryLatest | null>(null);
  const [rightTab, setRightTab] = useState<'watchlist' | 'discovery'>('watchlist');

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;

    void Promise.all(
      CROSS_ASSETS.map(async (asset) => {
        try {
          const snapshot = await api<Snapshot>(`/api/global-markets/${asset.id}`, { signal });
          const { series } = snapshot;
          if (!(series.price > 0 && Number.isFinite(series.price))) {
            throw new Error('无有效报价');
          }
          const sortedDays = Object.keys(series.closes ?? {}).sort().slice(-20);
          const points = sortedDays.map((day) => series.closes[day]).filter((v) => Number.isFinite(v));
          const pct = series.reference > 0 ? (series.price / series.reference - 1) * 100 : undefined;
          const quote: CrossAssetQuote = {
            id: asset.id,
            name: asset.name,
            ticker: asset.ticker,
            group: asset.group,
            color: asset.color,
            value: series.price,
            pct,
            points,
            time: stamp(series.asOf).replace(/\//g, '-').slice(5),
            status: snapshot.fallback ? '缓存' : undefined
          };
          if (!signal.aborted) {
            setCrossAssets((prev) => ({ ...prev, [asset.id]: quote }));
          }
        } catch {
          if (!signal.aborted) {
            setCrossAssets((prev) => ({
              ...prev,
              [asset.id]: prev[asset.id] ?? {
                id: asset.id,
                name: asset.name,
                ticker: asset.ticker,
                group: asset.group,
                color: asset.color,
                points: [],
                status: '暂不可用'
              }
            }));
          }
        }
      })
    );

    void api<MarketPulseWorkspace>('/api/market-pulse/latest', { signal })
      .then((result) => {
        if (!signal.aborted) {
          setPulse(result);
        }
      })
      .catch(() => {
        if (!signal.aborted) {
          setPulse(null);
        }
      })
      .finally(() => {
        if (!signal.aborted) {
          setPulseLoaded(true);
        }
      });

    void api<WatchlistItem[]>('/api/watchlist', { signal })
      .then((result) => {
        if (!signal.aborted && Array.isArray(result)) {
          setWatchlist(result);
        }
      })
      .catch(() => {
        if (!signal.aborted) {
          setWatchlist([]);
        }
      })
      .finally(() => {
        if (!signal.aborted) {
          setWatchlistLoaded(true);
        }
      });

    void api<StockDiscoveryLatest>('/api/quant/stock-discoveries/latest', { signal })
      .then((result) => {
        if (!signal.aborted) {
          setDiscovery(result);
        }
      })
      .catch(() => {
        if (!signal.aborted) {
          setDiscovery(null);
        }
      });

    return () => controller.abort();
  }, [refreshRevision]);

  const breadth = pulse?.breadth;
  const regime = pulse?.regime;
  const stageLabel = STAGE_LABELS[regime?.marketStage ?? ''] ?? '待校准';
  const confidence = regime?.confidenceScore != null && Number.isFinite(regime.confidenceScore)
    ? Math.max(0, Math.min(100, regime.confidenceScore)) : undefined;

  const { leadingSectors, coolingSectors, maxSectorAbs } = useMemo(() => {
    const valid = (pulse?.sectors ?? []).filter((s): s is SectorRotation & { return1d: number } =>
      s.return1d != null && Number.isFinite(s.return1d)
    );
    const sorted = [...valid].sort((a, b) => b.return1d - a.return1d);
    const leading = sorted.filter((s) => s.return1d > 0).slice(0, 4);
    const leadingCodes = new Set(leading.map((s) => s.sectorCode));
    const cooling = [...valid]
      .filter((s) => !leadingCodes.has(s.sectorCode) && s.return1d < 0)
      .sort((a, b) => a.return1d - b.return1d)
      .slice(0, 4);
    const maxAbs = Math.max(1, ...[...leading, ...cooling].map((s) => Math.abs(s.return1d)));
    return { leadingSectors: leading, coolingSectors: cooling, maxSectorAbs: maxAbs };
  }, [pulse?.sectors]);

  const { movers, maxMoverAbs, watchUpCount, watchDownCount } = useMemo(() => {
    const valid = watchlist.filter((item) => item.quoteValid && item.changePct != null && Number.isFinite(item.changePct));
    const up = valid.filter((item) => (item.changePct ?? 0) > 0).length;
    const down = valid.filter((item) => (item.changePct ?? 0) < 0).length;
    const ranked = [...valid].sort((a, b) => Math.abs(b.changePct ?? 0) - Math.abs(a.changePct ?? 0)).slice(0, 6);
    const maxAbs = Math.max(1, ...ranked.map((item) => Math.abs(item.changePct ?? 0)));
    return { movers: ranked, maxMoverAbs: maxAbs, watchUpCount: up, watchDownCount: down };
  }, [watchlist]);

  const discoveryReport = discovery && 'report' in discovery ? discovery.report : undefined;
  const admittedCandidates = useMemo(
    () => (discoveryReport?.candidates ?? []).filter((c) => c.admitted).slice(0, 5),
    [discoveryReport]
  );

  const upCount = breadth?.advanceCount ?? 0;
  const flatCount = breadth?.flatCount ?? 0;
  const downCount = breadth?.declineCount ?? 0;
  const totalCount = upCount + flatCount + downCount;
  const upPct = totalCount > 0 ? (upCount / totalCount) * 100 : 0;
  const flatPct = totalCount > 0 ? (flatCount / totalCount) * 100 : 0;
  const downPct = totalCount > 0 ? (downCount / totalCount) * 100 : 0;

  return (
    <section className="dashboard-intel-deck" aria-label="市场结构与个人投研总览">
      {/* Layer 1: Cross-Asset Macro Wind Ribbon */}
      <div className="di-macro-ribbon" role="region" aria-label="跨资产宏观风向">
        <div className="di-macro-lead">
          <span className="di-kicker">CROSS-ASSET // 跨资产风向</span>
          <small>黄金与加密资产 20 日走势</small>
        </div>
        <div className="di-macro-grid">
          {CROSS_ASSETS.map((asset) => {
            const q = crossAssets[asset.id];
            return (
              <button
                key={asset.id}
                type="button"
                className="di-macro-tile"
                style={{ '--asset-accent': asset.color } as React.CSSProperties}
                onClick={() => onChangeView('globalMarkets', asset.id)}
              >
                <div className="di-macro-meta">
                  <span className="di-macro-ticker">{asset.ticker}</span>
                  <strong>{asset.name}</strong>
                  <small>{q?.status || q?.time || '读取中'}</small>
                </div>
                <Sparkline points={q?.points ?? []} color={asset.color} id={asset.id} />
                <div className="di-macro-quote">
                  <strong>{q?.value != null ? price(q.value) : '—'}</strong>
                  <span data-sign={signAttr(q?.pct)}>{formatSignedPct(q?.pct)}</span>
                </div>
              </button>
            );
          })}
        </div>
      </div>

      {/* Layer 2: Asymmetric Intelligence Split (1.35fr : 1fr) */}
      <div className="di-split-grid">
        {/* Left: A-Share Market Pulse & Sector Leaders */}
        <section className="di-card di-pulse-card" aria-label="A股市场脉搏与主线行业">
          <header className="di-card-head">
            <div className="di-card-title">
              <span className="di-kicker">MARKET PULSE // 市场脉搏</span>
              <h3>A 股内部结构与主线行业</h3>
            </div>
            <div className="di-card-actions">
              {pulse?.businessDate && <time className="di-date-pill">{pulse.businessDate}</time>}
              <button type="button" className="di-link-btn" onClick={() => onChangeView('marketPulse')}>
                进入市场机会 <span aria-hidden="true">↗</span>
              </button>
            </div>
          </header>

          {!pulseLoaded ? (
            <p className="di-empty" role="status">正在读取最新市场脉搏截面…</p>
          ) : !pulse || pulse.qualityStatus === 'UNAVAILABLE' ? (
            <div className="di-empty-box">
              <p>当日市场脉搏快照尚未生成，可前往市场机会刷新计算。</p>
              <button type="button" className="di-link-btn" onClick={() => onChangeView('marketPulse')}>
                打开市场机会 ↗
              </button>
            </div>
          ) : (
            <>
              <div className="di-pulse-telemetry">
                <div className="di-regime-box">
                  <div className="di-conf-ring" title={`市场状态规则分 ${confidence ?? '—'}/100，反映数据完整程度`}>
                    <svg viewBox="0 0 48 48" aria-hidden="true">
                      <circle className="di-ring-track" cx="24" cy="24" r="19" />
                      <circle
                        className="di-ring-fill"
                        cx="24"
                        cy="24"
                        r="19"
                        pathLength="100"
                        strokeDasharray={`${confidence ?? 0} 100`}
                      />
                    </svg>
                    <b>{confidence ?? '—'}</b>
                  </div>
                  <div className="di-regime-copy">
                    <strong>{stageLabel}</strong>
                    <div className="di-dim-pills">
                      <span>趋势 <b>{STATE_LABELS[regime?.trendState ?? ''] ?? '—'}</b></span>
                      <span>量能 <b>{STATE_LABELS[regime?.liquidityState ?? ''] ?? '—'}</b></span>
                      <span>风险 <b>{STATE_LABELS[regime?.riskAppetiteState ?? ''] ?? '—'}</b></span>
                      <span>轮动 <b>{STATE_LABELS[regime?.rotationState ?? ''] ?? '—'}</b></span>
                    </div>
                  </div>
                </div>

                <div className="di-internals-strip">
                  <div className="di-kpi">
                    <span>上涨占比</span>
                    <strong data-sign={breadth?.advanceRatio != null ? (breadth.advanceRatio >= 0.5 ? '1' : '-1') : undefined}>
                      {formatRatio(breadth?.advanceRatio)}
                    </strong>
                  </div>
                  <div className="di-kpi">
                    <span>涨跌中位数</span>
                    <strong data-sign={signAttr(breadth?.medianChangePct)}>
                      {formatSignedPct(breadth?.medianChangePct)}
                    </strong>
                  </div>
                  <div className="di-kpi">
                    <span>全市场成交额</span>
                    <strong>{formatTrillion(breadth?.totalAmount)}</strong>
                  </div>
                </div>
              </div>

              {totalCount > 0 && (
                <div className="di-tug-wrap">
                  <div className="di-tug-bar" aria-hidden="true">
                    <span className="is-up" style={{ width: `${upPct}%` }} />
                    <span className="is-flat" style={{ width: `${flatPct}%` }} />
                    <span className="is-down" style={{ width: `${downPct}%` }} />
                  </div>
                  <div className="di-tug-labels">
                    <span data-sign="1">上涨 {upCount.toLocaleString('zh-CN')}</span>
                    <span>平盘 {flatCount.toLocaleString('zh-CN')}</span>
                    <span data-sign="-1">下跌 {downCount.toLocaleString('zh-CN')}</span>
                  </div>
                </div>
              )}

              <div className="di-sectors-split">
                <div className="di-sector-col">
                  <div className="di-col-label">
                    <i className="is-up" aria-hidden="true" />
                    <span>今日领涨主线</span>
                    <small>TOP 4</small>
                  </div>
                  {leadingSectors.length ? (
                    <ul className="di-sector-list">
                      {leadingSectors.map((sector, idx) => (
                        <li key={sector.sectorCode}>
                          <button type="button" onClick={() => onChangeView('marketPulse', sector.sectorCode, pulse?.businessDate)}>
                            <span className="di-rank">0{idx + 1}</span>
                            <span className="di-name">{sector.sectorName}</span>
                            <span className="di-bar-track" aria-hidden="true">
                              <i className="is-up" style={{ width: `${(Math.abs(sector.return1d) / maxSectorAbs) * 100}%` }} />
                            </span>
                            <strong data-sign={signAttr(sector.return1d)}>{formatSignedPct(sector.return1d)}</strong>
                          </button>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="di-empty-inline">暂无行业排行</p>
                  )}
                </div>

                <div className="di-sector-col">
                  <div className="di-col-label">
                    <i className="is-down" aria-hidden="true" />
                    <span>今日降温方向</span>
                    <small>BOTTOM 4</small>
                  </div>
                  {coolingSectors.length ? (
                    <ul className="di-sector-list">
                      {coolingSectors.map((sector, idx) => (
                        <li key={sector.sectorCode}>
                          <button type="button" onClick={() => onChangeView('marketPulse', sector.sectorCode, pulse?.businessDate)}>
                            <span className="di-rank">0{idx + 1}</span>
                            <span className="di-name">{sector.sectorName}</span>
                            <span className="di-bar-track" aria-hidden="true">
                              <i className="is-down" style={{ width: `${(Math.abs(sector.return1d) / maxSectorAbs) * 100}%` }} />
                            </span>
                            <strong data-sign={signAttr(sector.return1d)}>{formatSignedPct(sector.return1d)}</strong>
                          </button>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="di-empty-inline">暂无行业排行</p>
                  )}
                </div>
              </div>
            </>
          )}
        </section>

        {/* Right: Personal Watchlist Movers / Strategy Discovery Switcher */}
        <section className="di-card di-personal-card" aria-label="个人自选异动与策略发现">
          <header className="di-card-head">
            <div className="di-card-title">
              <span className="di-kicker">PERSONAL DESK // 个人决策台</span>
              <div className="di-tab-switch" role="tablist" aria-label="个人决策台视图">
                <button
                  type="button"
                  role="tab"
                  aria-selected={rightTab === 'watchlist'}
                  onClick={() => setRightTab('watchlist')}
                >
                  自选异动
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={rightTab === 'discovery'}
                  onClick={() => setRightTab('discovery')}
                >
                  策略发现
                </button>
              </div>
            </div>
            <button
              type="button"
              className="di-link-btn"
              onClick={() => onChangeView(rightTab === 'watchlist' ? 'watchlist' : 'strategy')}
            >
              {rightTab === 'watchlist' ? '自选' : '策略'} <span aria-hidden="true">↗</span>
            </button>
          </header>

          {rightTab === 'watchlist' ? (
            !watchlistLoaded ? (
              <p className="di-empty" role="status">正在读取自选股行情…</p>
            ) : !movers.length ? (
              <div className="di-empty-box">
                <p>当前还没有可用的自选行情，添加关注标的即可在这里追踪当日异动。</p>
                <button type="button" className="di-link-btn" onClick={() => onChangeView('watchlist')}>
                  去管理自选 ↗
                </button>
              </div>
            ) : (
              <>
                <div className="di-watch-summary">
                  <span>已跟踪 <b>{watchlist.length}</b> 只</span>
                  <span>
                    <em data-sign="1">{watchUpCount} 涨</em>
                    <i>/</i>
                    <em data-sign="-1">{watchDownCount} 跌</em>
                  </span>
                </div>
                <ul className="di-mover-list">
                  {movers.map((item) => {
                    const pctVal = item.changePct ?? 0;
                    const mag = (Math.abs(pctVal) / maxMoverAbs) * 50;
                    const isUp = pctVal >= 0;
                    return (
                      <li key={`${item.type}-${item.code}`}>
                        <button type="button" onClick={() => onChangeView('watchlist')}>
                          <div className="di-mover-id">
                            <strong>{item.name || item.code}</strong>
                            <small>{item.code}</small>
                          </div>
                          <div className="di-mover-track" aria-hidden="true">
                            <span className="di-zero-line" />
                            <i
                              className={isUp ? 'is-up' : 'is-down'}
                              style={isUp ? { left: '50%', width: `${mag}%` } : { right: '50%', width: `${mag}%` }}
                            />
                          </div>
                          <div className="di-mover-quote">
                            <span>{item.price != null ? price(item.price) : '—'}</span>
                            <strong data-sign={signAttr(pctVal)}>{formatSignedPct(pctVal)}</strong>
                          </div>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              </>
            )
          ) : !admittedCandidates.length ? (
            <div className="di-empty-box">
              <p>暂无最新一期通过门禁的量化股票发现候选，可前往策略工作台运行或查看历史记录。</p>
              <button type="button" className="di-link-btn" onClick={() => onChangeView('strategy')}>
                前往策略工作台 ↗
              </button>
            </div>
          ) : (
            <>
              <div className="di-watch-summary">
                <span>最新发现截面 <b>{discoveryReport?.as_of_date ?? '—'}</b></span>
                <span>通过门禁 <b>{admittedCandidates.length}</b> 只</span>
              </div>
              <ul className="di-discovery-list">
                {admittedCandidates.map((candidate, idx) => (
                  <li key={candidate.code}>
                    <button type="button" onClick={() => onChangeView('strategy')}>
                      <span className="di-rank">0{idx + 1}</span>
                      <div className="di-mover-id">
                        <strong>{candidate.name}</strong>
                        <small>{candidate.code} · {candidate.sector_names.slice(0, 2).join(' / ') || '全市场'}</small>
                      </div>
                      <span className="di-discovery-tag">通过门禁</span>
                    </button>
                  </li>
                ))}
              </ul>
            </>
          )}
        </section>
      </div>
    </section>
  );
}
