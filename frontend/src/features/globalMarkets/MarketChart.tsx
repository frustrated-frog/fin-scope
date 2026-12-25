import { useId, useState } from 'react';
import { MA_CONFIG, type MaKey, type MaPoint } from './analytics';
import { price, signed, stamp, type CandlePoint, type PlotLine } from './markets';

const W = 900;
const H = 316;
const left = 72;
const right = 22;
const top = 22;
const bottom = 32;
const activityTop = 324;
const activityBottom = 412;
const activityChartHeight = 446;
const compactNumber = new Intl.NumberFormat('zh-CN', { notation: 'compact', maximumFractionDigits: 1 });
const tradedNumber = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 8 });
type Activity = { field: 'volume' | 'turnover'; unit: string };

function candleColor(bar: CandlePoint) {
  return bar.close === bar.open ? 'gm-candle-flat' : bar.close > bar.open ? 'gm-up' : 'gm-down';
}

export function MarketChart({
  lines = [],
  candles = [],
  percent = false,
  intraday = false,
  activity,
  movingAverages,
  referenceLine
}: {
  lines?: PlotLine[];
  candles?: CandlePoint[];
  percent?: boolean;
  intraday?: boolean;
  activity?: Activity;
  movingAverages?: Partial<Record<MaKey, MaPoint[]>>;
  referenceLine?: number;
}) {
  const fill = useId().replace(/:/g, '');
  const [hover, setHover] = useState<string>();
  const [pointerY, setPointerY] = useState<number>();
  const [keyboardActive, setKeyboardActive] = useState(false);

  const candlestick = candles.length > 0;
  const days = candlestick
    ? candles.map((bar) => bar.day)
    : Array.from(new Set(lines.flatMap((l) => l.points.map((p) => p.day)))).sort();

  if (!days.length) {
    return <div className="gm-nochart">当前区间没有可对齐的日线</div>;
  }

  const first = Date.parse(days[0]);
  const end = Date.parse(days[days.length - 1]);
  const maEntries = candlestick && movingAverages
    ? (Object.entries(movingAverages) as [MaKey, MaPoint[] | undefined][])
        .filter((entry): entry is [MaKey, MaPoint[]] => Boolean(entry[1]?.length))
    : [];
  const rawValues = candlestick
    ? [
        ...candles.flatMap((bar) => [bar.low, bar.high]),
        ...maEntries.flatMap(([, pts]) => pts.map((p) => p.value))
      ]
    : [
        ...lines.flatMap((l) => l.points.map((p) => p.value)),
        ...(referenceLine !== undefined && Number.isFinite(referenceLine) ? [referenceLine] : []),
        ...(percent ? [0] : [])
      ];

  const low = Math.min(...rawValues);
  const high = Math.max(...rawValues);
  const pad = (high - low) * 0.1 || Math.max(Math.abs(low) * 0.002, 0.01);
  const min = low - pad;
  const max = high + pad;
  const indices = new Map(days.map((day, index) => [day, index]));
  const slot = (W - left - right) / days.length;
  const bodyWidth = Math.min(18, Math.max(2, slot * 0.68));
  const x = (d: string) => (candlestick
    ? left + slot * ((indices.get(d) ?? 0) + 0.5)
    : left + (W - left - right) * (Date.parse(d) - first) / Math.max(1, end - first));
  const y = (v: number) => top + (H - top - bottom) * (max - v) / (max - min);

  const isActive = Boolean(hover && days.includes(hover)) || keyboardActive;
  const current = hover && days.includes(hover) ? hover : days[days.length - 1];
  const currentIndex = indices.get(current) ?? 0;
  const currentCandle = candlestick ? candles[currentIndex] : undefined;
  const prevCandle = candlestick && currentIndex > 0 ? candles[currentIndex - 1] : undefined;
  const currentChangePct = currentCandle && prevCandle && prevCandle.close > 0
    ? ((currentCandle.close / prevCandle.close) - 1) * 100
    : currentCandle && currentCandle.open > 0
      ? ((currentCandle.close / currentCandle.open) - 1) * 100
      : undefined;

  const activityLabel = activity?.field === 'turnover' ? '成交额' : '成交量';
  const activityName = activity?.unit ? `${activityLabel}（${activity.unit}）` : activityLabel;
  const activityMax = activity ? Math.max(0, ...candles.map((bar) => bar[activity.field] ?? 0)) : 0;
  const currentActivity = activity ? currentCandle?.[activity.field] : undefined;
  const chartHeight = activity ? activityChartHeight : H;
  const activityY = (value: number) => activityBottom - (activityBottom - activityTop) * value / activityMax;
  const fmt = (v: number) => (percent ? `${signed(v)}%` : price(v));
  const labels = Array.from(new Set([0, 1, 2, 3, 4].map((i) => days[Math.round((days.length - 1) * i / 4)])));
  const zeroLineValue = percent ? 0 : referenceLine;

  const cursorX = x(current);
  const anchorY = (() => {
    if (pointerY !== undefined && Number.isFinite(pointerY)) {
      return Math.max(top, Math.min(H - bottom, pointerY));
    }
    if (currentCandle) {
      return y(currentCandle.close);
    }
    const linePoint = lines.map((l) => l.points.find((pt) => pt.day === current)).find(Boolean);
    return linePoint ? y(linePoint.value) : (top + H - bottom) / 2;
  })();

  const cursorXPct = (cursorX / W) * 100;
  const flipLeft = cursorXPct > 56;
  const tooltipTopPct = Math.max(4, Math.min(54, ((anchorY / chartHeight) * 100) - 10));

  return (
    <div className="gm-plot">
      <div className="gm-plot-stage">
        <svg
          viewBox={`0 0 ${W} ${chartHeight}`}
          role="img"
          tabIndex={0}
          aria-label={
            candlestick
              ? `日 K 线${activity ? '及' + activityLabel : ''}，使用左右方向键查看每日数据`
              : intraday
                ? '分时走势，使用左右方向键查看报价'
                : '历史日线，使用左右方向键查看每日数值'
          }
          onPointerMove={(e) => {
            const svg = e.currentTarget;
            const matrix = svg.getScreenCTM();
            if (!matrix) {
              return;
            }
            const pt = new DOMPoint(e.clientX, e.clientY).matrixTransform(matrix.inverse());
            setHover(days.reduce((a, b) => (Math.abs(x(b) - pt.x) < Math.abs(x(a) - pt.x) ? b : a)));
            setPointerY(pt.y);
          }}
          onPointerLeave={() => {
            setHover(undefined);
            setPointerY(undefined);
          }}
          onFocus={() => setKeyboardActive(true)}
          onBlur={() => {
            setKeyboardActive(false);
            setHover(undefined);
            setPointerY(undefined);
          }}
          onKeyDown={(e) => {
            if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
              e.preventDefault();
              setKeyboardActive(true);
              setPointerY(undefined);
              setHover(days[Math.max(0, Math.min(days.length - 1, days.indexOf(current) + (e.key === 'ArrowLeft' ? -1 : 1)))]);
            }
          }}
        >
          {lines.length > 0 && (
            <defs>
              <linearGradient id={fill} x2="0" y2="1">
                <stop stopColor={lines[0].asset.color} stopOpacity=".24" />
                <stop offset="1" stopColor={lines[0].asset.color} stopOpacity=".01" />
              </linearGradient>
            </defs>
          )}

          {[0, 1, 2, 3, 4].map((i) => {
            const v = max - (max - min) * i / 4;
            return (
              <g key={i}>
                <line className="gm-gridline" x1={left} x2={W - right} y1={y(v)} y2={y(v)} />
                <text x={left - 9} textAnchor="end" y={y(v) + 4}>{fmt(v)}</text>
              </g>
            );
          })}

          {zeroLineValue !== undefined && zeroLineValue >= min && zeroLineValue <= max && (
            <line
              className="gm-baseline"
              x1={left}
              x2={W - right}
              y1={y(zeroLineValue)}
              y2={y(zeroLineValue)}
            />
          )}

          {labels.map((day, i) => (
            <text
              key={day}
              x={x(day)}
              y={chartHeight - 8}
              textAnchor={i === labels.length - 1 ? 'end' : i === 0 ? 'start' : 'middle'}
            >
              {intraday ? stamp(day).slice(-5) : day.slice(5)}
            </text>
          ))}

          {candles.map((bar) => {
            const center = x(bar.day);
            const bodyTop = y(Math.max(bar.open, bar.close));
            const bodyHeight = Math.max(1.25, y(Math.min(bar.open, bar.close)) - bodyTop);
            return (
              <g key={bar.day} className={candleColor(bar)}>
                <line x1={center} x2={center} y1={y(bar.high)} y2={y(bar.low)} stroke="currentColor" strokeWidth={1.15} />
                <rect x={center - bodyWidth / 2} y={bodyTop} width={bodyWidth} height={bodyHeight} rx={0.8} fill="currentColor" />
              </g>
            );
          })}

          {maEntries.map(([key, pts]) => {
            if (pts.length < 2) {
              return null;
            }
            const d = pts.map((p, i) => `${i ? 'L' : 'M'}${x(p.day).toFixed(2)},${y(p.value).toFixed(2)}`).join(' ');
            return (
              <path
                key={key}
                data-ma={key}
                className="gm-ma-line"
                d={d}
                stroke={MA_CONFIG[key].color}
                fill="none"
                strokeWidth={1.45}
                strokeLinejoin="round"
                strokeLinecap="round"
              />
            );
          })}

          {lines.map(({ asset, points }) => {
            const firstPoint = points[0];
            const lastPoint = points[points.length - 1];
            if (points.length === 1) {
              return <circle key={asset.id} cx={x(firstPoint.day)} cy={y(firstPoint.value)} r="2.5" fill={asset.color} />;
            }
            const path = points.map((p, i) => `${i ? 'L' : 'M'}${x(p.day).toFixed(2)},${y(p.value).toFixed(2)}`).join(' ');
            return (
              <g key={asset.id}>
                {!percent && (
                  <path
                    d={`${path} L${x(lastPoint.day)},${H - bottom} L${x(firstPoint.day)},${H - bottom} Z`}
                    fill={`url(#${fill})`}
                  />
                )}
                <path
                  d={path}
                  stroke={asset.color}
                  fill="none"
                  strokeWidth={percent ? 2.15 : 2.5}
                  strokeLinejoin="round"
                  strokeLinecap="round"
                />
              </g>
            );
          })}

          {activity && (
            <g aria-label={activityName}>
              <text className="gm-axis-label" x={left} y={activityTop - 13}>{activityName}</text>
              {activityMax > 0 ? (
                <>
                  {[activityMax, activityMax / 2, 0].map((value) => (
                    <g key={value}>
                      <line className="gm-gridline" x1={left} x2={W - right} y1={activityY(value)} y2={activityY(value)} />
                      <text x={left - 9} y={activityY(value) + 4} textAnchor="end">{compactNumber.format(value)}</text>
                    </g>
                  ))}
                  {candles.map((bar) => {
                    const value = bar[activity.field];
                    if (value == null) {
                      return null;
                    }
                    const barY = activityY(value);
                    return (
                      <rect
                        key={bar.day}
                        className={`gm-activity-bar ${candleColor(bar)}`}
                        fill="currentColor"
                        x={x(bar.day) - bodyWidth / 2}
                        y={barY}
                        width={bodyWidth}
                        height={Math.max(1, activityBottom - barY)}
                      />
                    );
                  })}
                </>
              ) : (
                <text x={(left + W - right) / 2} y={(activityTop + activityBottom) / 2} textAnchor="middle">
                  当前区间暂无{activityLabel}数据
                </text>
              )}
            </g>
          )}

          {isActive && (
            <>
              <line className="gm-cursor" x1={cursorX} x2={cursorX} y1={top} y2={activity ? activityBottom : H - bottom} />
              <line className="gm-cursor gm-cursor-h" x1={left} x2={W - right} y1={anchorY} y2={anchorY} />
              {lines.map((l) => {
                const p = l.points.find((pt) => pt.day === current);
                return p && <circle key={l.asset.id} cx={cursorX} cy={y(p.value)} r="4" fill={l.asset.color} stroke="rgba(10,18,29,0.85)" strokeWidth="1.5" />;
              })}
            </>
          )}
        </svg>

        {isActive && (
          <div
            className={`gm-tooltip${flipLeft ? ' is-left' : ' is-right'}`}
            style={{
              top: `${tooltipTopPct}%`,
              ...(flipLeft
                ? { right: `${100 - cursorXPct + 2}%` }
                : { left: `${cursorXPct + 2}%` })
            }}
            role="status"
          >
            <time className="gm-tooltip-time">{intraday ? stamp(current) : current}</time>

            {currentCandle && (
              <div className="gm-tooltip-rows">
                <div><span>开</span><b>{price(currentCandle.open)}</b></div>
                <div><span>高</span><b className="gm-up">{price(currentCandle.high)}</b></div>
                <div><span>低</span><b className="gm-down">{price(currentCandle.low)}</b></div>
                <div><span>收</span><b>{price(currentCandle.close)}</b></div>
                {currentChangePct !== undefined && (
                  <div>
                    <span>涨跌</span>
                    <b className={currentChangePct >= 0 ? 'gm-up' : 'gm-down'}>{signed(currentChangePct)}%</b>
                  </div>
                )}
              </div>
            )}

            {maEntries.length > 0 && (
              <div className="gm-tooltip-rows gm-tooltip-divider">
                {maEntries.map(([key, pts]) => {
                  const hit = pts.find((pt) => pt.day === current);
                  if (!hit) {
                    return null;
                  }
                  return (
                    <div key={key}>
                      <span><i style={{ background: MA_CONFIG[key].color }} />{MA_CONFIG[key].label}</span>
                      <b>{price(hit.value)}</b>
                    </div>
                  );
                })}
              </div>
            )}

            {activity && (
              <div className="gm-tooltip-rows gm-tooltip-divider">
                <div>
                  <span>{activityLabel}</span>
                  <b>{currentActivity == null ? '无数据' : `${tradedNumber.format(currentActivity)} ${activity.unit}`}</b>
                </div>
              </div>
            )}

            {lines.length > 0 && (
              <div className="gm-tooltip-rows">
                {lines.map((l) => {
                  const p = l.points.find((pt) => pt.day === current);
                  return (
                    <div key={l.asset.id}>
                      <span><i style={{ background: l.asset.color }} />{l.asset.name}</span>
                      <b className={percent && p ? (p.value >= 0 ? 'gm-up' : 'gm-down') : ''}>
                        {p ? fmt(p.value) : '无日线'}
                      </b>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
