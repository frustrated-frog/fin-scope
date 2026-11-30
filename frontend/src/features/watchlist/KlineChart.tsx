import { useId, useMemo } from 'react';
import type { StockMarketEvent, StockPriceLevel } from './stockMarketAnalysis';

/** 后端 daily-bars 返回的单根日 K 记录。 */
export type DailyBarPoint = {
  code?: string;
  market?: string;
  tradeDate?: string;
  open?: number;
  high?: number;
  low?: number;
  close?: number;
  volume?: number;
  amount?: number;
  amplitude?: number;
  changePct?: number;
  turnoverRate?: number;
  adjustment?: string;
  isComplete?: boolean;
};

const VIEW_W = 1_024;
const PRICE_TOP = 22;
const PRICE_BOTTOM = 356;
const VOLUME_TOP = 382;
const VOLUME_BOTTOM = 464;
const PLOT_LEFT = 18;
const PLOT_RIGHT = 950;
const LABEL_X = 1_010;
const DATA_GUTTER = 8;

/**
 * 手写 SVG 日 K 图。以宽坐标系与自适应柱宽绘制，避免密集日线互相覆盖而显得模糊。
 * A 股配色沿用红涨绿跌，价格与成交量使用独立绘图区。
 */
export function KlineChart({ bars, events = [], levels = [], showMovingAverages = true, visibleBars, selectedDay, onSelectDay, bands, signal }: {
  bars: DailyBarPoint[];
  bands?:({low:number;high:number}|null)[]; signal?:{day:string;label:string};
  visibleBars?: number; selectedDay?: string; onSelectDay?: (day:string)=>void;
  events?: StockMarketEvent[];
  levels?: StockPriceLevel[];
  showMovingAverages?: boolean;
}) {
  const priceClip = useId();
  const geometry = useMemo(() => layout(bars,visibleBars,bands), [bars,visibleBars,bands]);
  if (!geometry) {
    return <p className="muted watchlist-kline-empty">暂无日线数据</p>;
  }

  const { candles, priceMin, priceMax, ticks, dateTicks, movingAverages } = geometry;
  const eventsByDate = new Map<string, StockMarketEvent[]>();
  for (const event of events) {
    const existing = eventsByDate.get(event.date) ?? [];
    existing.push(event);
    eventsByDate.set(event.date, existing);
  }
  const referenceLevels = new Map<number, string[]>();
  for (const level of levels) {
    for (const [value, label] of [[level.high, `${level.sessions} 日高点`], [level.low, `${level.sessions} 日低点`]] as const) {
      if (value != null && value >= priceMin && value <= priceMax) {
        referenceLevels.set(value, [...(referenceLevels.get(value) ?? []), label]);
      }
    }
  }

  return (
    <svg
      className="watchlist-kline-svg"
      viewBox={`0 0 ${VIEW_W} 500`}
      preserveAspectRatio="xMidYMid meet"
      role="img"
      aria-label={`最近 ${candles.length} 个交易日日 K 线`}
      tabIndex={onSelectDay?0:undefined}
      onKeyDown={e=>{
        if (onSelectDay && ['ArrowLeft','ArrowRight','Home','End'].includes(e.key)) {
          e.preventDefault();
          const i=candles.findIndex(c=>c.date===selectedDay);
          const next=e.key==='Home'?0:e.key==='End'?candles.length-1:Math.min(candles.length-1,Math.max(0,i+(e.key==='ArrowLeft'?-1:1)));
          onSelectDay(candles[next].date);
        }
      }}
      onPointerMove={e=>{
        const transform=e.currentTarget.getScreenCTM();
        if (onSelectDay && transform) {
          const x=new DOMPoint(e.clientX,e.clientY).matrixTransform(transform.inverse()).x;
          const c=candles.reduce((a,b)=>Math.abs(a.x-x)<=Math.abs(b.x-x)?a:b);
          onSelectDay(c.date);
        }
      }}
      shapeRendering="geometricPrecision"
    >
      <title>{`最近 ${candles.length} 个交易日日 K 线`}</title>
      <defs>
        <clipPath id={priceClip}>
          <rect x={PLOT_LEFT} y={PRICE_TOP} width={PLOT_RIGHT - PLOT_LEFT} height={PRICE_BOTTOM - PRICE_TOP} />
        </clipPath>
      </defs>
      <rect className="watchlist-kline-plot-bg" x={PLOT_LEFT} y={PRICE_TOP} width={PLOT_RIGHT - PLOT_LEFT} height={PRICE_BOTTOM - PRICE_TOP} rx="12" />
      <rect className="watchlist-kline-volume-bg" x={PLOT_LEFT} y={VOLUME_TOP} width={PLOT_RIGHT - PLOT_LEFT} height={VOLUME_BOTTOM - VOLUME_TOP} rx="8" />
      <text className="watchlist-kline-axis-title" x={PLOT_RIGHT} y="14" textAnchor="end">价格（元）</text>
      <text className="watchlist-kline-axis-title" x={PLOT_LEFT} y={VOLUME_TOP - 8}>成交量</text>

      {ticks.map((tick) => {
        const y = priceY(tick.value, priceMin, priceMax);
        return (
          <g key={tick.label} className="watchlist-kline-gridline">
            <line x1={PLOT_LEFT} x2={PLOT_RIGHT} y1={y} y2={y} />
            <text x={LABEL_X} y={y + 4} textAnchor="end">{tick.label}</text>
          </g>
        );
      })}

      {dateTicks.map((tick) => (
        <text key={tick.index} className="watchlist-kline-date" x={tick.x} y="489" textAnchor={tick.anchor}>{tick.label}</text>
      ))}

      {bands && (['high','low'] as const).map(side=>{
        const values=bands.slice(-candles.length);
        const path=values.map((v,i)=>v?(i>0 && values[i-1]?'L':'M')+candles[i].x+' '+priceY(v[side],priceMin,priceMax):'').join(' ');
        return <path key={side} d={path} clipPath={`url(#${priceClip})`} fill="none" stroke="#89b1cd" strokeWidth="1.25" strokeDasharray="4 2"/>;
      })}
      {signal && candles.filter(c=>c.date===signal.day).map(c=><g key={c.date}><circle cx={c.x} cy={PRICE_TOP+4} r={4} fill="#edba77"/><text x={c.x<700?c.x+6:c.x-6} y={PRICE_TOP+9} textAnchor={c.x<700?'start':'end'} fill="#edba77" fontSize="12">{signal.label}</text><title>{c.date} {signal.label}</title></g>)}
      {showMovingAverages && movingAverages.map((average) => (
        <path key={average.window} className={`watchlist-kline-ma watchlist-kline-ma-${average.window}`} clipPath={`url(#${priceClip})`} d={average.path} />
      ))}

      {[...referenceLevels].map(([value, labels]) => <g key={value} className="stock-kline-reference">
        <line x1={PLOT_LEFT} x2={PLOT_RIGHT} y1={priceY(value, priceMin, priceMax)} y2={priceY(value, priceMin, priceMax)} />
        <title>{`此前 ${labels.join(' / ')} ${value.toFixed(2)}，不含最新交易日`}</title>
      </g>)}

      {candles.map((c) => (
        <rect
          key={`vol-${c.index}`}
          className={`watchlist-kline-volume ${c.up ? 'watchlist-up' : 'watchlist-down'}`}
          x={c.x - c.bodyWidth / 2}
          y={VOLUME_BOTTOM - c.volumeRatio * (VOLUME_BOTTOM - VOLUME_TOP)}
          width={c.bodyWidth}
          height={Math.max(1, c.volumeRatio * (VOLUME_BOTTOM - VOLUME_TOP))}
        />
      ))}

      {candles.filter((candle) => eventsByDate.has(candle.date)).map((candle) => {
        const dailyEvents = eventsByDate.get(candle.date)!;
        const description = dailyEvents.map((event) => `${event.label}，收盘 ${event.price.toFixed(2)}，参考 ${event.referenceValue.toFixed(2)}${event.ratio == null ? '' : `，${event.ratio.toFixed(2)} 倍均量`}`).join('；');
        return <g key={`event-${candle.date}`} className="stock-kline-event" tabIndex={0} role="img" aria-label={`${candle.date} ${description}`}>
          <title>{`${candle.date}：${description}`}</title>
          <circle cx={candle.x} cy={VOLUME_TOP + 8} r="4" />
        </g>;
      })}

      {candles.map((c) => (
        <g key={c.index} className={`watchlist-kline-candle ${c.up ? 'watchlist-up' : 'watchlist-down'}`}>
          <line x1={c.x} x2={c.x} y1={c.wickTop} y2={c.wickBottom} />
          <rect x={c.x - c.bodyWidth / 2} y={c.bodyTop} width={c.bodyWidth} height={Math.max(1.5, c.bodyHeight)} />
        </g>
      ))}
      {candles.filter(c=>c.date===selectedDay).map(c=><line key={c.date} x1={c.x} x2={c.x} y1={PRICE_TOP} y2={VOLUME_BOTTOM} stroke="#88b8d3" strokeDasharray="3 4"/>)}
    </svg>
  );
}

function layout(bars: DailyBarPoint[], visibleBars?:number,bands?:({low:number;high:number}|null)[]) {
  if (!bars || bars.length === 0) {
    return null;
  }
  const history = bars.filter((bar) => bar.high != null && bar.low != null && bar.open != null && bar.close != null);
  const values=visibleBars?history.slice(-visibleBars):history;
  if (values.length === 0) {
    return null;
  }

  const bounds=bands?.slice(-values.length).filter((v):v is {low:number;high:number}=>v!==null)??[];
  const rawMax = Math.max(...values.map((bar) => bar.high as number),...bounds.map(v=>v.high));
  const rawMin = Math.min(...values.map((bar) => bar.low as number),...bounds.map(v=>v.low));
  const rawSpan = rawMax - rawMin || Math.max(rawMax * 0.02, 1);
  const padding = Math.max(rawSpan * 0.07, rawMax * 0.002, 0.01);
  const priceMax = rawMax + padding;
  const priceMin = Math.max(0, rawMin - padding);
  const volumeMax = Math.max(1, ...values.map((bar) => bar.volume ?? 0));
  const n = values.length;
  const dataLeft = PLOT_LEFT + DATA_GUTTER;
  const dataRight = PLOT_RIGHT - DATA_GUTTER;
  const plotWidth = dataRight - dataLeft;
  const step = n > 1 ? plotWidth / (n - 1) : plotWidth;
  const bodyWidth = Math.max(1.35, Math.min(10, step * 0.68));
  const candleX = (index: number) => n === 1 ? dataLeft + plotWidth / 2 : dataLeft + index * step;

  const candles = values.map((bar, index) => {
    const x = candleX(index);
    const open = bar.open as number;
    const close = bar.close as number;
    const bodyTop = priceY(Math.max(open, close), priceMin, priceMax);
    const bodyBottom = priceY(Math.min(open, close), priceMin, priceMax);
    return {
      index,
      x,
      bodyWidth,
      up: close >= open,
      wickTop: priceY(bar.high as number, priceMin, priceMax),
      wickBottom: priceY(bar.low as number, priceMin, priceMax),
      bodyTop,
      bodyHeight: Math.abs(bodyBottom - bodyTop),
      volumeRatio: Math.min(1, (bar.volume ?? 0) / volumeMax),
      date: bar.tradeDate ?? ''
    };
  });

  const ticks = Array.from({ length: 5 }, (_, index) => {
    const value = priceMin + ((priceMax - priceMin) * index) / 4;
    return { value, label: value.toFixed(2) };
  });
  const datePositions = [0, Math.floor((n - 1) / 3), Math.floor((n - 1) * 2 / 3), n - 1]
    .filter((index, position, all) => all.indexOf(index) === position);
  const dateTicks = datePositions.map((index) => ({
    index,
    x: candleX(index),
    label: compactDate(candles[index].date),
    anchor: index === 0 ? 'start' : index === n - 1 ? 'end' : 'middle'
  }));

  const movingAverages = [5, 20, 60]
    .filter((window) => history.length >= window)
    .map((window) => ({ window, path: movingAveragePath(history, window, candleX, priceMin, priceMax, history.length - n) }));

  return { candles, priceMin, priceMax, ticks, dateTicks, movingAverages };
}

function movingAveragePath(
  bars: DailyBarPoint[],
  window: number,
  candleX: (index: number) => number,
  priceMin: number,
  priceMax: number,
  offset: number
) {
  let rolling = 0;
  const points: string[] = [];
  bars.forEach((bar, index) => {
    rolling += bar.close as number;
    if (index >= window) {
      rolling -= bars[index - window].close as number;
    }
    if (index >= window - 1 && index >= offset) {
      const command = points.length === 0 ? 'M' : 'L';
      points.push(`${command}${candleX(index-offset).toFixed(2)},${priceY(rolling / window, priceMin, priceMax).toFixed(2)}`);
    }
  });
  return points.join(' ');
}

function priceY(price: number, priceMin: number, priceMax: number) {
  const span = priceMax - priceMin || 1;
  return PRICE_TOP + (1 - (price - priceMin) / span) * (PRICE_BOTTOM - PRICE_TOP);
}

function compactDate(value: string) {
  const match = value.match(/^\d{4}-(\d{2})-(\d{2})$/);
  return match ? `${match[1]}-${match[2]}` : value;
}
