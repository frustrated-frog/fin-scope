import { useEffect, useMemo, useRef, useState } from 'react';

import { api } from '../../shared/api/client';
import { buildMarketTransitionDecision } from './marketPulseDecision';
import { useMarketReading } from './useMarketReading';
import { MarketTransitionPanel } from './MarketTransitionPanel';
import { DailyResearchPanel } from './DailyResearchPanel';
import type { DailyMarketReview, MarketBreadth, MarketInternalHistoryPoint, MarketPulseBackfillResult, MarketPulseHistoryPoint, MarketPulseWorkspace, MarketRegime, StockDiscoveryMarketContext } from './marketPulseTypes';
import { MarketPanorama } from './MarketPanorama';
import { MarketDailyReading } from './MarketDailyReading';
import { PersonalMarketPanel } from './PersonalMarketPanel';
import type { PersonalChange } from './personalMarket';
import { confirmationLabels } from './sectorObservation';
import { RadarOverview } from './RadarOverview';
import { BreadthWorkspace } from './BreadthWorkspace';
import './MarketPulseTerminal.css';

const qualityLabels = { READY: '行情就绪', PARTIAL: '部分缺失', STALE: '行情过期', UNAVAILABLE: '暂无行情' };

const stageLabels: Record<string, string> = {
  RISK_ON: '放量进攻',
  HIGH_LEVEL_DIVERGENCE: '高位分歧',
  SELL_OFF: '风险释放',
  POST_SELL_OFF_REPAIR: '急跌后修复',
  RANGE_ROTATION: '震荡轮动',
  INSUFFICIENT_DATA: '数据不足'
};

const stateLabels: Record<string, string> = {
  UPTREND: '上行', RANGE: '震荡', DOWNTREND: '下行',
  EXPANDING: '放量', NORMAL: '常态', SHRINKING: '缩量',
  HIGH: '偏高', NEUTRAL: '中性', LOW: '偏低',
  FAST: '快速', SLOW: '缓慢',
  EMERGING: '萌芽', ACCELERATING: '加速', PERSISTENT: '持续', OVERHEATED: '过热',
  FADING: '退潮', REVERSING: '反转试探', WEAK: '弱势', INSUFFICIENT_DATA: '数据不足',
  ...confirmationLabels
};

type ViewProps = {
  entry?: { sector: string; date?: string };
  addToast: (message: string, type?: 'success' | 'error' | 'info') => void;
  setMessage: (message: string) => void;
  onOpenStockDiscovery?: (context?: StockDiscoveryMarketContext) => void;
  onOpenStock?: (code: string) => void;
  onOpenWatchlist?: (code?: string, reportId?: number) => void;
  onOpenEvent?: (change: PersonalChange) => void;
};

function label(value?: string) {
  return value ? stateLabels[value] ?? stageLabels[value] ?? value : '—';
}

function percent(value?: number, sourceIsPercent = false) {
  if (value == null || !Number.isFinite(value)) {
    return '—';
  }
  const normalized = sourceIsPercent ? value : value * 100;
  return `${normalized > 0 ? '+' : ''}${normalized.toFixed(2)}%`;
}

function marketAmount(value?: number) {
  if (value == null || !Number.isFinite(value)) {
    return '—';
  }
  return `${(value / 1_000_000_000_000).toFixed(2)} 万亿`;
}

function ratioText(value?: number) {
  if (value == null || !Number.isFinite(value)) {
    return '—';
  }
  return `${(value * 100).toFixed(2)}%`;
}

function signedDecimal(value?: number) {
  if (value == null || !Number.isFinite(value)) {
    return '—';
  }
  return `${value > 0 ? '+' : ''}${value.toFixed(1)}`;
}

function dateText(value?: string | number[]) {
  if (Array.isArray(value)) {
    return `${value[0]}-${String(value[1]).padStart(2, '0')}-${String(value[2]).padStart(2, '0')}`;
  }
  return value ?? '—';
}

function isStockDiscoveryCopy(value: string) {
  return value.includes('股票') || value.includes('候选') || value.includes('模型门禁');
}

function marketLevelItems(items?: string[]) {
  return items?.filter(item => !isStockDiscoveryCopy(item)) ?? [];
}

function MarketTape({ regimes }: { regimes: MarketRegime[] }) {
  return (
    <section className="market-pulse-tape" aria-label="市场节奏轨">
      <header>
        <div><span>05D RHYTHM</span><h4>市场节奏轨</h4></div>
        <small>每个节点是当日收盘后的冻结判断</small>
      </header>
      <div className="market-pulse-tape-track">
        {regimes.length ? regimes.slice(0, 5).reverse().map((item) => {
          const dailyReturn = item.features?.return1d;
          const direction = dailyReturn != null && dailyReturn < 0 ? 'down' : 'up';
          return (
            <article key={dateText(item.businessDate)} className={`market-pulse-tape-node ${direction}`}>
              <div className="mp-tape-top"><time>{dateText(item.businessDate).slice(5)}</time><small data-sign={dailyReturn == null ? undefined : Math.sign(dailyReturn) || undefined}>{percent(dailyReturn)}</small></div>
              <span className="mp-tape-dot" aria-hidden="true" />
              <strong>{stageLabels[item.marketStage ?? ''] ?? '待判断'}</strong>
            </article>
          );
        }) : <p className="market-pulse-inline-empty">积累每日快照后，这里会显示行情节奏。</p>}
      </div>
    </section>
  );
}

function signedInteger(value?: number) {
  if (value == null || !Number.isFinite(value)) {
    return '—';
  }
  return `${value > 0 ? '+' : ''}${Math.round(value).toLocaleString('zh-CN')}`;
}

type ParsedChange = { metric: string; verb: string; value: string; tone: 'up' | 'down' | 'neutral' };
function parseChangeItem(raw: string): ParsedChange | null {
  const match = raw.match(/^(.+?)(提升|改善|增强|放大|扩大|上升|增加|回升|缩减|转弱|回落|下降|收缩|减少|走弱)\s*(.+)$/);
  if (!match) {
    return null;
  }
  const [, metric, verb, value] = match;
  const downVerbs = new Set(['缩减', '转弱', '回落', '下降', '收缩', '减少', '走弱']);
  return { metric: metric.trim(), verb, value: value.trim(), tone: downVerbs.has(verb) ? 'down' : 'up' };
}

type ParsedSectorItem = {
  name: string;
  returns: Array<{ label: string; value: string; sign: number }>;
  score?: number;
  stage?: string;
};
function parseSectorItem(raw: string): ParsedSectorItem | null {
  const colonIdx = raw.indexOf('：');
  if (colonIdx <= 0) {
    return null;
  }
  const name = raw.slice(0, colonIdx).trim();
  const rest = raw.slice(colonIdx + 1);
  const returns: Array<{ label: string; value: string; sign: number }> = [];
  for (const m of rest.matchAll(/(\d+日)\s*([+-]?\d+(?:\.\d+)?%)/g)) {
    const val = m[2];
    returns.push({ label: m[1], value: val, sign: val.startsWith('-') ? -1 : 1 });
  }
  const scoreMatch = rest.match(/轮动分\s*(\d+(?:\.\d+)?)/);
  const stageMatch = rest.match(/阶段\s*([^，,、\s]+)/);
  if (!returns.length && !scoreMatch && !stageMatch) {
    return null;
  }
  return {
    name,
    returns,
    score: scoreMatch ? Number(scoreMatch[1]) : undefined,
    stage: stageMatch ? stageMatch[1] : undefined,
  };
}

function SectorMomentumCard({ title, items, tone }: { title: string; items: string[]; tone: 'up' | 'down' }) {
  return (
    <section className={`market-pulse-review-list mp-sector-deck is-${tone}`}>
      <header className="mp-review-list-head">
        <div className="mp-review-head-left">
          <span className={`mp-tone-dot is-${tone}`} aria-hidden="true" />
          <h4>{title}</h4>
        </div>
        <span className="mp-review-count">{items.length}</span>
      </header>
      {items.length ? (
        <ul className="mp-sector-rows">
          {items.map((item, idx) => {
            const parsed = parseSectorItem(item);
            if (!parsed) {
              return <li key={item} className="mp-sector-fallback">{item}</li>;
            }
            return (
              <li key={item} className="mp-sector-row">
                <div className="mp-sector-main">
                  <span className="mp-sector-rank">{String(idx + 1).padStart(2, '0')}</span>
                  <strong className="mp-sector-name">{parsed.name}</strong>
                  {parsed.stage && <span className="mp-sector-stage">{parsed.stage}</span>}
                </div>
                <div className="mp-sector-metrics">
                  {parsed.returns.map(r => (
                    <span key={r.label} className="mp-ret-pill" data-sign={r.sign}>
                      <small>{r.label}</small><b>{r.value}</b>
                    </span>
                  ))}
                  {parsed.score != null && (
                    <span className="mp-score-pill" title={`轮动分 ${parsed.score}`}>
                      <small>轮动</small>
                      <b>{parsed.score}</b>
                      <i aria-hidden="true"><em style={{ width: `${Math.max(0, Math.min(100, parsed.score))}%` }} /></i>
                    </span>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      ) : <p className="mp-empty-inline">当前没有新增变化。</p>}
    </section>
  );
}

function ReviewList({ title, items, tone }: { title: string; items?: string[]; tone?: 'catalyst' | 'risk' | 'watch' }) {
  const prefix = tone === 'risk' ? 'R' : tone === 'watch' ? 'W' : 'C';
  return (
    <section className={`market-pulse-review-list ${tone ? `is-${tone}` : ''}`}>
      <header className="mp-review-list-head">
        <div className="mp-review-head-left">
          <span className={`mp-tone-dot is-${tone ?? 'catalyst'}`} aria-hidden="true" />
          <h4>{title}</h4>
        </div>
        <span className="mp-review-count">{items?.length ?? 0}</span>
      </header>
      {items?.length ? (
        <ul className="mp-brief-list">
          {items.map((item, idx) => (
            <li key={item}>
              <span className="mp-brief-idx" aria-hidden="true">{prefix}{idx + 1}</span>
              <span className="mp-brief-text">{item}</span>
            </li>
          ))}
        </ul>
      ) : <p className="mp-empty-inline">当前没有新增变化。</p>}
    </section>
  );
}

function DailyReviewPanel({ review, breadth }: { review?: DailyMarketReview; breadth?: MarketBreadth }) {
  if (!review) {
    return <section className="market-pulse-review-empty"><strong>今日复盘尚未生成</strong><p>刷新今日判断后，将按冻结行情事实生成复盘结论。</p></section>;
  }
  const leading = marketLevelItems(review.leadingSectors);
  const weakening = marketLevelItems(review.weakeningSectors);
  const catalysts = marketLevelItems(review.confirmedEvents);
  return (
    <section className="market-pulse-review" aria-label="今日收盘复盘">
      <header className="mp-review-masthead">
        <div><span>DAILY CLOSE REVIEW</span><h3>{review.headline ?? '今日结论待生成'}</h3></div>
        <small>{review.qualityStatus ?? 'PARTIAL'} · 规则复盘 · {review.businessDate ?? '—'}</small>
      </header>

      <div className="market-pulse-review-overview">
        <article>
          <span>市场内部</span>
          <p>{review.breadthConclusion ?? '市场宽度暂不可用。'}</p>
        </article>
      </div>

      <MarketChangeSummary breadth={breadth} />

      <div className={`market-pulse-review-columns ${catalysts.length ? 'has-catalysts' : 'is-two-col'}`}>
        <SectorMomentumCard title="正在增强" items={leading} tone="up" />
        <SectorMomentumCard title="正在降温" items={weakening} tone="down" />
        {catalysts.length > 0 && <ReviewList title="行业催化" items={catalysts} tone="catalyst" />}
      </div>

      {!catalysts.length && (
        <div className="mp-catalyst-quiet">
          <span className="mp-tone-dot is-catalyst" aria-hidden="true" />
          <strong>行业催化</strong>
          <span>暂无事件与行情分均较高的线索</span>
        </div>
      )}

      <div className="market-pulse-review-actions">
        <ReviewList title="当前风险" items={marketLevelItems(review.riskSignals)} tone="risk" />
        <ReviewList title="明日观察" items={marketLevelItems(review.nextSessionWatchlist)} tone="watch" />
      </div>
    </section>
  );
}

function MarketChangeSummary({ breadth }: { breadth?: MarketBreadth }) {
  const summary = breadth?.changeSummary;
  if (!summary) {
    return null;
  }
  const changes = summary.changes ?? [];
  return (
    <section className="market-pulse-change-summary" aria-label="今日结构变化">
      <header className="mp-delta-head">
        <div className="mp-delta-title">
          <span>DAY-OVER-DAY</span>
          <h4>今日结构变化</h4>
        </div>
        <strong className="mp-delta-headline">{summary.headline ?? '结构变化待判断'}</strong>
        <small className="mp-delta-date">对比 {summary.previousBusinessDate ?? '上一交易日'}</small>
      </header>
      <ul className="mp-delta-grid">
        {changes.map(item => {
          const parsed = parseChangeItem(item);
          if (!parsed) {
            return <li key={item} className="mp-delta-card is-neutral"><span>{item}</span></li>;
          }
          return (
            <li key={item} className={`mp-delta-card is-${parsed.tone}`}>
              <div className="mp-delta-card-top">
                <span className="mp-delta-metric">{parsed.metric}</span>
                <em className={`mp-delta-verb is-${parsed.tone}`}>
                  {parsed.tone === 'up' ? '↑' : '↓'} {parsed.verb}
                </em>
              </div>
              <strong className="mp-delta-val">{parsed.value}</strong>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function pathFor(points: MarketInternalHistoryPoint[], value: (point: MarketInternalHistoryPoint) => number | undefined,
                 y: (value: number) => number) {
  const width = 940;
  return points.reduce((path, point, index) => {
    const current = value(point);
    if (current == null || !Number.isFinite(current)) {
      return path;
    }
    const x = points.length === 1 ? width / 2 : index / (points.length - 1) * width;
    const connected = index > 0 && Number.isFinite(value(points[index - 1]));
    return `${path}${connected ? ' L' : ' M'} ${x.toFixed(1)} ${y(current).toFixed(1)}`;
  }, '');
}

function symmetricExtent(values: number[]) {
  return Math.max(1, ...values.map(value => Math.abs(value)));
}

function MarketInternalsHistory({ points }: { points?: MarketInternalHistoryPoint[] }) {
  const values = points ?? [];
  const [selectedIndex, setSelectedIndex] = useState(Math.max(0, values.length - 1));
  useEffect(() => {
    setSelectedIndex(Math.max(0, values.length - 1));
  }, [values.length]);
  if (!values.length) {
    return <section className="market-pulse-internals-history"><p className="market-pulse-inline-empty">积累全 A 日 K 后，这里会显示 60 日内部结构轨迹。</p></section>;
  }
  const selected = values[Math.min(selectedIndex, values.length - 1)];
  const balance = (point: MarketInternalHistoryPoint) => point.newHigh20Count == null || point.newLow20Count == null
    ? undefined : point.newHigh20Count - point.newLow20Count;
  const balances = values.map(item => balance(item) ?? 0);
  const adValues = values.map(item => item.advanceDeclineLine ?? 0);
  const oscillatorValues = values.map(item => item.mcclellanOscillator ?? 0);
  const balanceExtent = symmetricExtent(balances);
  const adExtent = symmetricExtent(adValues);
  const oscillatorExtent = symmetricExtent(oscillatorValues);
  const selectedX = values.length === 1 ? 470 : selectedIndex / (values.length - 1) * 940;
  return (
    <section className="market-pulse-internals-history" aria-label="60 日市场内部轨迹">
      <header><div><span>60D INTERNALS</span><h3>60 日市场内部轨迹</h3></div><p>日 K 样本轨迹 · 所选日有效 {selected.validCount ?? '—'} 只，覆盖范围与全市场快照不同。</p></header>
      <div className="market-pulse-internals-legend"><span className="advance">上涨比例</span><span className="ma20">MA20</span><span className="ma60">MA60</span><span className="balance">新高 - 新低</span><span className="ad">A-D Line</span><span className="pressure">上涨成交额占比</span><span className="oscillator">McClellan</span></div>
      <div className="market-pulse-internals-chart">
        <svg viewBox="0 0 940 435" role="img" aria-label="市场内部结构 60 日多轨图">
          <line x1="0" y1="120" x2="940" y2="120" className="divider" />
          <line x1="0" y1="215" x2="940" y2="215" className="divider" />
          <line x1="0" y1="310" x2="940" y2="310" className="divider" />
          <line x1="0" y1="375" x2="940" y2="375" className="divider" />
          <line x1="0" y1="167.5" x2="940" y2="167.5" className="zero" />
          <line x1="0" y1="262.5" x2="940" y2="262.5" className="zero" />
          <line x1="0" y1="405" x2="940" y2="405" className="zero" />
          <path d={pathFor(values, point => point.advanceRatio, value => 108 - value * 88)} className="advance" />
          <path d={pathFor(values, point => point.ma20Ratio, value => 108 - value * 88)} className="ma20" />
          <path d={pathFor(values, point => point.ma60Ratio, value => 108 - value * 88)} className="ma60" />
          <path d={pathFor(values, balance, value => 167.5 - value / balanceExtent * 35)} className="balance" />
          <path d={pathFor(values, point => point.advanceDeclineLine, value => 262.5 - value / adExtent * 35)} className="ad" />
          <path d={pathFor(values, point => point.advanceAmountRatio, value => 363 - value * 41)} className="pressure" />
          <path d={pathFor(values, point => point.mcclellanOscillator, value => 405 - value / oscillatorExtent * 23)} className="oscillator" />
          <line x1={selectedX} y1="12" x2={selectedX} y2="428" className="selected" />
        </svg>
        <input type="range" min="0" max={values.length - 1} value={Math.min(selectedIndex, values.length - 1)} aria-label="选择市场内部轨迹日期" onChange={event => setSelectedIndex(Number(event.target.value))} />
      </div>
      <div className="market-pulse-internals-selected">
        <time>{selected.businessDate ?? '—'}</time>
        <span><small>上涨比例</small><strong>{percent(selected.advanceRatio)}</strong></span>
        <span><small>MA20 / MA60</small><strong>{percent(selected.ma20Ratio)} / {percent(selected.ma60Ratio)}</strong></span>
        <span><small>新高 - 新低</small><strong>{signedInteger(balance(selected))}</strong></span>
        <span><small>A-D Line</small><strong>{signedInteger(selected.advanceDeclineLine)}</strong></span>
        <span><small>上涨额占比</small><strong>{ratioText(selected.advanceAmountRatio)}</strong></span>
        <span><small>McClellan</small><strong>{signedDecimal(selected.mcclellanOscillator)}</strong></span>
        <span><small>涨跌中位数</small><strong>{percent(selected.medianChangePct, true)}</strong></span>
      </div>
    </section>
  );
}

function HistoryPanel({ date, latest, points, internalPoints, backfilling, onBackfill, onSelect }: {
  date: string;
  latest: string;
  points?: MarketPulseHistoryPoint[];
  internalPoints?: MarketInternalHistoryPoint[];
  backfilling: boolean;
  onBackfill: (start: string, end: string) => void;
  onSelect: (date: string) => void;
}) {
  const [start, setStart] = useState(date);
  const [end, setEnd] = useState(date);
  const invalid = !start || !end || start > end || end > latest || Date.parse(end) - Date.parse(start) > 9 * 86400000;
  return (
    <section className="market-pulse-history">
      <header>
        <div><span>20D EVOLUTION</span><h3>近 20 日市场演变</h3></div>
        <div className="market-pulse-history-actions">
          <label>起始日<input type="date" value={start} max={latest} onChange={event => setStart(event.target.value)} /></label>
          <label>结束日<input type="date" value={end} min={start} max={latest} onChange={event => setEnd(event.target.value)} /></label>
          <button type="button" disabled={backfilling || invalid} onClick={() => onBackfill(start, end)}>
            {backfilling ? '正在重算…' : '重算区间快照'}
          </button>
        </div>
      </header>
      <p className="mpa-note" role={invalid ? 'alert' : undefined}>
        {invalid ? '请选择最晚截至最新交易日的连续 1 至 10 个自然日。' : '重算会更新所选区间的市场快照，最多 10 个自然日。不会补录模拟成交。'}
      </p>
      <MarketInternalsHistory points={internalPoints} />
      <div className="market-pulse-history-head"><span>日期 / 状态</span><span>当日结论</span><span>市场宽度</span><span>成交额</span><span>轮动分最高</span><span>操作</span></div>
      {points?.length ? points.map(point => (
        <article className="market-pulse-history-row" key={point.businessDate}>
          <div><time>{point.businessDate ?? '—'}</time><strong>{stageLabels[point.marketStage ?? ''] ?? '待判断'}</strong><small>规则分 {point.confidenceScore ?? '—'}</small></div>
          <p>{point.headline ?? '该日尚无复盘文案'}</p>
          <div className="market-pulse-history-breadth"><strong>{point.advanceRatio == null ? '—' : percent(point.advanceRatio)}</strong><i><b style={{ width: `${Math.max(0, Math.min(100, (point.advanceRatio ?? 0) * 100))}%` }} /></i><small>中位数 {percent(point.medianChangePct, true)}</small></div>
          <strong>{marketAmount(point.totalAmount)}</strong>
          <div><strong>{point.leadingSectorName ?? '—'}</strong><small>{point.leadingSectorScore == null ? '无评分' : `${point.leadingSectorScore} 分`}</small></div>
          <button type="button" className="market-pulse-history-open" disabled={!point.businessDate} onClick={() => point.businessDate && onSelect(point.businessDate)}>查看当日复盘</button>
        </article>
      )) : <p className="market-pulse-inline-empty">积累每日快照后，这里会显示市场演变。</p>}
    </section>
  );
}

export function MarketPulseView({ entry, addToast, setMessage, onOpenStockDiscovery, onOpenStock, onOpenWatchlist, onOpenEvent }: ViewProps) {
  const [focusSector, setFocusSector] = useState(entry?.sector);
  const [workspace, setWorkspace] = useState<MarketPulseWorkspace | null>(null);
  const [dates, setDates] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [backfilling, setBackfilling] = useState(false);
  const [view, setView] = useState<'reading' | 'panorama' | 'review' | 'transition' | 'breadth' | 'history'>(entry ? 'panorama' : 'reading');
  const loadRequest = useRef(0);
  const [loadError, setLoadError] = useState('');
  const [initialDate] = useState(entry?.date);
  const openSector = (code?: string) => {
    setFocusSector(code);
    setView('panorama');
  };

  const load = async (date?: string) => {
    const requestId = ++loadRequest.current;
    setLoading(true);
    setLoadError('');
    try {
      const [nextWorkspace, nextDates] = await Promise.all([
        api<MarketPulseWorkspace>(date ? `/api/market-pulse/${date}` : '/api/market-pulse/latest'),
        api<string[]>('/api/market-pulse/dates')
      ]);
      if (requestId !== loadRequest.current) {
        return;
      }
      if (!nextWorkspace || !(nextWorkspace.qualityStatus in qualityLabels) || !Array.isArray(nextDates)
          || (nextWorkspace.qualityStatus !== 'UNAVAILABLE' && !nextWorkspace.businessDate)) {
        throw new Error('市场快照不完整');
      }
      if (date && nextWorkspace.businessDate !== date) {
        throw new Error('返回的行情与所选交易日不符');
      }
      if (nextWorkspace.breadth?.businessDate && nextWorkspace.breadth.businessDate !== nextWorkspace.businessDate) {
        throw new Error('市场宽度与交易日不符');
      }
      setWorkspace(nextWorkspace);
      setDates([...new Set(nextDates)].filter(item => /^\d{4}-\d{2}-\d{2}$/.test(item)).sort().reverse());
      return nextWorkspace;
    } catch (error) {
      if (requestId === loadRequest.current) {
        const reason = error instanceof Error ? error.message : '市场机会加载失败';
        setLoadError(reason);
        addToast(reason, 'error');
      }
    } finally {
      if (requestId === loadRequest.current) {
        setLoading(false);
      }
    }
  };

  useEffect(() => {
    void load(initialDate);
    return () => { loadRequest.current += 1; };
  }, [initialDate]);

  const refresh = async (notify = true) => {
    const businessDate = workspace?.businessDate;
    const historical = businessDate && dates[0] && businessDate !== dates[0];
    let target = businessDate;
    setRefreshing(true);
    setMessage(businessDate ? `正在补刷新 ${businessDate} 市场机会判断` : '正在补刷新市场机会判断');
    try {
      if (historical) {
        const result = await api<MarketPulseBackfillResult>(
          `/api/market-pulse/backfill?startDate=${businessDate}&endDate=${businessDate}`,
          { method: 'POST' }
        );
        if (result.status !== 'SUCCEEDED' || !result.results?.some(item => item.businessDate === businessDate)) {
          throw new Error(result.failures?.[businessDate] ?? `${businessDate} 市场机会判断补刷新失败`);
        }
      } else {
        const result = await api<{ businessDate?: string; status?: string }>('/api/market-pulse/refresh', { method: 'POST' });
        if (result.status !== 'SUCCEEDED') {
          throw new Error('市场刷新未成功');
        }
        target = result.businessDate ?? businessDate;
      }
      const refreshed = await load(target);
      if (!refreshed) {
        setMessage('刷新后未能载入行情');
        return;
      }
      const successMessage = `${refreshed.businessDate} 市场机会判断已补刷新`;
      if (notify) {
        addToast(successMessage, 'success');
      }
      setMessage(successMessage);
    } catch (error) {
      if (notify) {
        addToast(error instanceof Error ? error.message : '市场机会补刷新失败', 'error');
      }
      setMessage('市场机会补刷新失败');
    } finally {
      setRefreshing(false);
    }
  };

  const backfill = async (start: string, end: string) => {
    setBackfilling(true);
    setMessage(`正在重算 ${start} 至 ${end} 的市场快照`);
    try {
      const result = await api<MarketPulseBackfillResult>(
        `/api/market-pulse/backfill?startDate=${start}&endDate=${end}`, { method: 'POST' }
      );
      const completed = result.results?.length ?? 0;
      const failed = Object.keys(result.failures ?? {});
      const summary = `重算完成 ${completed} 个交易日${failed.length ? '，失败日期 ' + failed.join('、') : ''}`;
      if (completed && !await load(workspace?.businessDate)) {
        setMessage('重算后未能载入快照');
        return;
      }
      const ok = result.status === 'SUCCEEDED' && completed > 0 && !failed.length;
      addToast(summary, ok ? 'success' : 'error');
      setMessage(summary);
    } catch (error) {
      addToast(error instanceof Error ? error.message : '区间重算失败', 'error');
      setMessage('区间重算失败');
    } finally {
      setBackfilling(false);
    }
  };

  const openHistoricalReview = async (date: string) => {
    if (await load(date)) {
      setView('review');
    }
  };

  const regime = workspace?.regime;
  const sectors = useMemo(() => [...(workspace?.sectors ?? [])].sort((a, b) => b.rotationScore - a.rotationScore), [workspace]);
  const { reading: transitionReading } = useMarketReading(view === 'transition' ? workspace?.businessDate ?? '' : '', workspace?.generatedAt);
  const transitionDecision = useMemo(() => workspace ? buildMarketTransitionDecision(workspace, transitionReading) : null, [workspace, transitionReading]);

  if (loading && !workspace) {
    return <section className="market-pulse-page"><div className="market-pulse-loading" role="status">正在校准市场状态与行业轮动…</div></section>;
  }

  if (!workspace && loadError) {
    return <section className="market-pulse-page"><div className="market-pulse-empty" role="alert">
      <h3>行情读取失败</h3><p>{loadError}</p>
      <button type="button" onClick={() => void load(initialDate)}>重新读取</button>
    </div></section>;
  }

  if (!workspace || workspace.qualityStatus === 'UNAVAILABLE') {
    return (
      <section className="market-pulse-page">
        <div className="market-pulse-empty">
          <span aria-hidden="true">⌁</span><h3>还没有第一份市场判断</h3>
          <p>系统会在每个交易日 15:30 自动生成，错过定时点后每小时补跑一次。</p>
          <button type="button" onClick={() => void refresh()} disabled={refreshing || backfilling || loading}>立即补刷新</button>
        </div>
      </section>
    );
  }

  const confidence = regime?.confidenceScore;
  const currentStage = stageLabels[regime?.marketStage ?? ''] ?? '待校准';

  return (
    <section className={`market-pulse-page mp-hud-station${view === 'panorama' || view === 'reading' ? ' is-panorama' : view === 'review' ? ' is-radar' : view === 'breadth' ? ' is-breadth' : ''}`}
      onKeyDownCapture={event => { event.currentTarget.dataset.interaction = 'keyboard'; }}
      onPointerDownCapture={event => { event.currentTarget.dataset.interaction = 'pointer'; }}>
      {loadError && <div role="alert">{loadError} · 仍显示 {workspace.businessDate} 的快照</div>}
      {loading && <div role="status">正在切换市场快照…</div>}
      <header className="mp-intel-rail" aria-label="市场观察导航">
        <div className="mp-intel-brand">
          <div className="mp-intel-id">
            <span className="mp-intel-beacon" aria-hidden="true" />
            <span className="mp-intel-code">市场观察</span>
            <time className="mp-intel-date">{workspace.businessDate ?? 'LATEST'}</time>
          </div>
          <div className="mp-intel-status-row">
            <strong className="mp-intel-stage">{currentStage}</strong>
            <span className="mp-intel-conf" title={`市场状态规则分 ${confidence ?? '—'}/100，反映数据完整程度`}>
              <svg viewBox="0 0 24 24" aria-hidden="true">
                <circle className="mp-conf-track" cx="12" cy="12" r="9" />
                <circle className="mp-conf-arc" cx="12" cy="12" r="9" pathLength="100" strokeDasharray={`${confidence ?? 0} 100`} />
              </svg>
              <b>规则分 {confidence ?? '—'}</b>
            </span>
            <span className={`mp-intel-quality quality-${workspace.qualityStatus.toLowerCase()}`}>{qualityLabels[workspace.qualityStatus]}</span>
          </div>
        </div>
        <div className="mp-intel-ticker">
          <span><small>趋势</small><b>{label(regime?.trendState)}</b></span>
          <span><small>量能</small><b>{label(regime?.liquidityState)}</b></span>
          <span><small>风险偏好</small><b>{label(regime?.riskAppetiteState)}</b></span>
          <span><small>轮动</small><b>{label(regime?.rotationState)}</b></span>
        </div>
        <nav className="market-pulse-tabs" role="tablist" aria-label="市场机会视图">
          <button type="button" role="tab" data-ch="01" aria-selected={view === 'reading'} onClick={() => setView('reading')}>今日速读</button>
          <button type="button" role="tab" data-ch="02" aria-selected={view === 'panorama'} onClick={() => setView('panorama')}>市场全景</button>
          <button type="button" role="tab" data-ch="03" aria-selected={view === 'review'} onClick={() => setView('review')}>今日雷达</button>
          <button type="button" role="tab" data-ch="04" aria-selected={view === 'transition'} onClick={() => setView('transition')}>转折与情景</button>
          <button type="button" role="tab" data-ch="05" aria-selected={view === 'breadth'} onClick={() => setView('breadth')}>市场宽度</button>
          <button type="button" role="tab" data-ch="06" aria-selected={view === 'history'} onClick={() => setView('history')}>历史演变</button>
        </nav>
      </header>
      {view === 'review' && <RadarOverview workspace={workspace} stage={stageLabels[regime?.marketStage ?? ''] ?? '等待判断'}
        dimensions={[{ name: '趋势', value: label(regime?.trendState) }, { name: '流动性', value: label(regime?.liquidityState) }, { name: '风险偏好', value: label(regime?.riskAppetiteState) }, { name: '轮动速度', value: label(regime?.rotationState) }]}
        dates={dates} refreshing={refreshing || backfilling || loading} onLoad={date => void load(date)} onRefresh={() => void refresh()} />}
      {view !== 'reading' && view !== 'panorama' && view !== 'review' && view !== 'breadth' && <header className="market-pulse-hero">
        <div className="market-pulse-hero-main">
          <p className="market-pulse-kicker">MARKET REGIME · {workspace.businessDate ?? 'LATEST'}</p>
          <h3>{stageLabels[regime?.marketStage ?? ''] ?? '等待判断'}</h3>
          <p>{regime?.explanation ?? '正在等待足够行情数据形成判断。'}</p>
          <div className="market-pulse-regime-strip" aria-label="市场状态维度">
            <span><small>趋势</small><strong>{label(regime?.trendState)}</strong></span>
            <span><small>流动性</small><strong>{label(regime?.liquidityState)}</strong></span>
            <span><small>风险偏好</small><strong>{label(regime?.riskAppetiteState)}</strong></span>
            <span><small>轮动速度</small><strong>{label(regime?.rotationState)}</strong></span>
          </div>
        </div>
        <div className="market-pulse-confidence">
          <span className={`quality-${workspace.qualityStatus.toLowerCase()}`}>{qualityLabels[workspace.qualityStatus]}</span>
          <div className="market-pulse-confidence-dial">
            <svg viewBox="0 0 120 120" aria-hidden="true">
              <circle className="dial-track" cx="60" cy="60" r="49" />
              <circle className="dial-value" cx="60" cy="60" r="49" pathLength="100"
                strokeDasharray={`${Math.max(0, Math.min(100, regime?.confidenceScore ?? 0))} 100`} />
            </svg>
            <strong>{regime?.confidenceScore ?? '—'}</strong>
          </div>
          <small>市场状态规则分 / 100</small>
        </div>
        <div className="market-pulse-controls">
          <div className="market-pulse-auto-refresh" aria-label="自动刷新计划">
            <span>自动更新</span><strong>交易日 15:30</strong><small>错过后每小时补跑</small>
          </div>
          <label><span>历史截面</span><select value={workspace.businessDate ?? ''} onChange={(event) => void load(event.target.value)}>
            {!dates.length && <option value={workspace.businessDate}>{workspace.businessDate}</option>}
            {dates.map(date => <option key={date} value={date}>{date}</option>)}
          </select></label>
          <button type="button" aria-label="立即补刷新" title={`补刷新当前查看日期 ${workspace.businessDate ?? ''}`} onClick={() => void refresh()} disabled={refreshing || backfilling || loading}>{refreshing ? '正在计算…' : '立即补刷新'}</button>
        </div>
      </header>}

      {view === 'reading' && <MarketDailyReading key={workspace.businessDate} workspace={workspace} dates={dates} onRefresh={() => void refresh()} refreshing={refreshing || backfilling || loading} onLoad={date => void load(date)} onOpenPanorama={() => openSector()} onOpenSector={openSector} onOpenBreadth={() => setView('breadth')} />}

      {view === 'panorama' && <MarketPanorama initialSector={focusSector} workspace={workspace} dates={dates} refreshing={refreshing || backfilling || loading}
        onLoad={date => void load(date)} onRefresh={() => void refresh()} onOpenStock={onOpenStock} onOpenStockDiscovery={onOpenStockDiscovery} />}

      {view === 'review' && <>
        {workspace.businessDate && <DailyResearchPanel businessDate={workspace.businessDate} sectors={sectors}
          refreshKey={workspace.generatedAt} onOpenStockDiscovery={onOpenStockDiscovery} onOpenStock={onOpenStock}>
          <DailyReviewPanel review={workspace.dailyReview} breadth={workspace.breadth} />
          <PersonalMarketPanel key={workspace.businessDate} businessDate={workspace.businessDate} sectors={sectors}
            refreshKey={workspace.generatedAt} addToast={addToast} onOpenWatchlist={onOpenWatchlist} onOpenEvent={onOpenEvent} onOpenStockDiscovery={onOpenStockDiscovery} />
        </DailyResearchPanel>}
      </>}

      {view === 'transition' && transitionDecision && <MarketTransitionPanel decision={transitionDecision} reading={transitionReading}
        onOpenStockDiscovery={context => onOpenStockDiscovery?.(context)} />}

      {view === 'history' && <><MarketTape regimes={workspace.recentRegimes ?? []} /><HistoryPanel key={workspace.businessDate} date={workspace.businessDate ?? ''} latest={dates[0] ?? workspace.businessDate ?? ''} points={workspace.historyPoints} internalPoints={workspace.breadth?.history} backfilling={backfilling || refreshing || loading} onBackfill={backfill} onSelect={(date) => void openHistoricalReview(date)} /></>}

      {view === 'breadth' && <BreadthWorkspace key={workspace.businessDate} workspace={workspace} dates={dates} refreshing={refreshing || backfilling || loading}
        loading={loading} onLoad={date => void load(date)} onRefresh={() => void refresh()} />}
    </section>
  );
}
