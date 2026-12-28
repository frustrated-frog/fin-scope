import { useEffect, useId, useMemo, useRef, useState } from 'react';
import type { CSSProperties } from 'react';

export interface EquityObservation {
  at: string;
  equity: number;
  benchmark: number | null;
  control?: number;
}

export interface ComparisonCurve {
  curve: EquityObservation[];
  capital: number;
  name: string;
}

const colors = ['#63dcce', '#b69ef5', '#8fa8bf'];
const fmt = (v: number) => `${v > 0 ? '+' : ''}${v.toFixed(2)}%`;

function chartSeries(
  points: EquityObservation[],
  capital: number,
  name: string,
  base?: ComparisonCurve,
  controlLabel?: string,
  benchmarkLabel = '股票池等权基准'
) {
  if (!(capital > 0)) {
    return [];
  }
  const values = (key: 'equity' | 'benchmark' | 'control') =>
    points.map((p) => (p[key] != null && Number.isFinite(p[key]) ? (p[key]! / capital - 1) * 100 : null));
  const series = [{ label: name, color: colors[0], values: values('equity'), dashed: false }];
  if (base && base.capital > 0) {
    const aligned = new Map(base.curve.map((p) => [Date.parse(p.at), p.equity]));
    series.push({
      label: base.name,
      color: colors[1],
      dashed: false,
      values: points.map((p) => {
        const equity = aligned.get(Date.parse(p.at));
        return equity != null && Number.isFinite(equity) ? (equity / base.capital - 1) * 100 : null;
      })
    });
  } else if (points.some((p) => p.control != null)) {
    series.push({ label: controlLabel ?? '同期对照', color: colors[1], values: values('control'), dashed: false });
  }
  series.push({ label: benchmarkLabel, color: colors[2], values: values('benchmark'), dashed: true });
  return series;
}

export function ExperimentReturnChart({
  points,
  capital,
  name,
  base,
  controlLabel,
  benchmarkLabel,
  selection,
  multiYear
}: {
  points: EquityObservation[];
  capital: number;
  name: string;
  base?: ComparisonCurve;
  controlLabel?: string;
  benchmarkLabel?: string;
  selection?: { index: number; first?: number; choose: (index: number) => void };
  multiYear?: boolean;
}) {
  const svg = useRef<SVGSVGElement>(null);
  const gradient = useId();
  const [width, setWidth] = useState(640);
  const [localCursor, inspect] = useState<number>();
  const cursor = selection?.index ?? localCursor;
  const [hovering, setHovering] = useState(false);

  useEffect(() => {
    const node = svg.current;
    if (!node || typeof ResizeObserver === 'undefined') {
      return;
    }
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(220, entry.contentRect.width)));
    observer.observe(node);
    return () => observer.disconnect();
  }, [points.length]);

  const lines = useMemo(
    () => chartSeries(points, capital, name, base, controlLabel, benchmarkLabel),
    [points, capital, name, base, controlLabel, benchmarkLabel]
  );
  const last = points.length - 1;
  const left = 46;
  const right = width - 66;
  const top = 16;
  const bottom = 216;
  const height = 248;

  const plot = useMemo(() => {
    let low = 0;
    let high = 0;
    for (const line of lines) {
      for (const v of line.values) {
        if (v != null) {
          low = Math.min(low, v);
          high = Math.max(high, v);
        }
      }
    }
    const ideal = Math.max(high - low, 0.04) / 4;
    const magnitude = 10 ** Math.floor(Math.log10(ideal));
    const step = ([1, 2, 2.5, 5, 10].find((n) => n * magnitude >= ideal) ?? 10) * magnitude;
    const min = Math.floor(low / step) * step;
    const max = Math.max(min + step, Math.ceil(high / step) * step);
    const y = (v: number) => bottom - ((v - min) / (max - min)) * (bottom - top);
    const x = (i: number) => left + ((right - left) * i) / Math.max(1, last);
    const paths = lines.map((line) => {
      let move = true;
      return line.values
        .map((v, i) => {
          if (v == null) {
            move = true;
            return '';
          }
          const part = `${move ? 'M' : 'L'}${x(i).toFixed(2)} ${y(v).toFixed(2)}`;
          move = false;
          return part;
        })
        .join(' ');
    });
    const ticks = Array.from({ length: Math.round((max - min) / step) + 1 }, (_, i) => min + i * step);
    const ends = lines
      .flatMap((line, lineIndex) => {
        const v = line.values[last];
        return v != null ? [{ lineIndex, v, at: y(v) }] : [];
      })
      .sort((a, b) => a.at - b.at);
    for (let i = 1; i < ends.length; i++) {
      ends[i].at = Math.max(ends[i].at, ends[i - 1].at + 18);
    }
    for (let i = ends.length - 1; i >= 0; i--) {
      ends[i].at = Math.min(ends[i].at, i === ends.length - 1 ? bottom : ends[i + 1].at - 18);
    }
    return { x, y, paths, ticks, ends };
  }, [lines, last, right]);

  if (!points.length || !(capital > 0)) {
    return <p>暂无可绘制的净值记录。</p>;
  }

  const first = Math.min(last, Math.max(0, selection?.first ?? 0));
  const index = Math.max(first, Math.min(cursor ?? last, last));
  const stamp = points[index].at.slice(0, 16).replace('T', ' ');
  const cursorX = plot.x(index);
  const cursorXPct = (cursorX / width) * 100;
  const flipLeft = cursorXPct > 58;

  function selectPoint(point: number) {
    const next = Math.max(first, Math.min(last, point));
    if (selection) {
      selection.choose(next);
    } else {
      inspect(next);
    }
  }

  function inspectPointer(event: React.PointerEvent<SVGSVGElement>) {
    const rect = event.currentTarget.getBoundingClientRect();
    const position = ((event.clientX - rect.left) * width) / rect.width;
    setHovering(true);
    selectPoint(Math.round(((position - left) / Math.max(1, right - left)) * last));
  }

  return (
    <figure className="return-plot">
      <figcaption>
        <b>累计收益率</b>
        <time>{stamp}</time>
      </figcaption>
      <div className="return-key">
        {lines.map((line, i) => (
          <span key={i} style={{ '--series': line.color } as CSSProperties} data-dashed={line.dashed}>
            <i />
            {line.label}
            <b>{line.values[index] != null ? fmt(line.values[index]!) : '—'}</b>
          </span>
        ))}
      </div>
      <div className="return-stage">
        <svg
          ref={svg}
          viewBox={`0 0 ${width} ${height}`}
          aria-label="各时点策略与基准累计收益率"
          role="img"
          onPointerMove={inspectPointer}
          onPointerDown={inspectPointer}
          onPointerLeave={() => {
            setHovering(false);
            inspect(undefined);
          }}
        >
          <defs>
            <linearGradient id={gradient} x1="0" x2="0" y1="0" y2="1">
              <stop stopColor={colors[0]} stopOpacity=".24" />
              <stop offset=".68" stopColor={colors[0]} stopOpacity=".05" />
              <stop offset="1" stopColor={colors[0]} stopOpacity="0" />
            </linearGradient>
          </defs>
          {plot.ticks.map((t) => (
            <g key={t}>
              <line
                x1={left}
                x2={right}
                y1={plot.y(t)}
                y2={plot.y(t)}
                stroke={t === 0 ? 'rgba(110, 193, 248, 0.48)' : 'rgba(145, 188, 226, 0.12)'}
                strokeWidth={t === 0 ? 1.25 : 1}
                strokeDasharray={t === 0 ? undefined : '3 5'}
              />
              <text x={left - 7} y={plot.y(t) + 4} textAnchor="end">
                {Number(t.toFixed(4))}%
              </text>
            </g>
          ))}
          {lines[0].values.every((v) => v != null) && (
            <path d={`${plot.paths[0]} L${plot.x(last)} ${bottom} H${left} Z`} fill={`url(#${gradient})`} />
          )}
          {lines.map((line, i) => (
            <path
              key={i}
              d={plot.paths[i]}
              stroke={line.color}
              strokeWidth={i === 0 ? 2.25 : 1.65}
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeDasharray={line.dashed ? '5 4' : undefined}
              fill="none"
            />
          ))}
          {plot.ends.map(({ lineIndex, v, at }) => (
            <g key={lineIndex}>
              <path
                d={`M${plot.x(last)} ${plot.y(v)} l5 0 L${right + 9} ${at}`}
                fill="none"
                stroke={lines[lineIndex].color}
                strokeOpacity=".72"
              />
              <text x={right + 12} y={at + 4} style={{ fill: lines[lineIndex].color, fontWeight: lineIndex === 0 ? 700 : 550 }}>
                {fmt(v)}
              </text>
            </g>
          ))}
          {cursor != null && (
            <g>
              <line
                x1={cursorX}
                x2={cursorX}
                y1={top}
                y2={bottom}
                stroke="#63dcce"
                strokeOpacity=".72"
                strokeDasharray="3 4"
              />
              {lines.map(
                (l, i) =>
                  l.values[index] != null && (
                    <circle
                      key={i}
                      cx={cursorX}
                      cy={plot.y(l.values[index]!)}
                      r={i === 0 ? 4.4 : 3.4}
                      fill={l.color}
                      stroke="#0d151d"
                      strokeWidth="1.5"
                    />
                  )
              )}
            </g>
          )}
          {[...new Set([0, Math.round(last / 2), last])].map((i) => (
            <text key={i} x={plot.x(i)} y="238" textAnchor="middle">
              {multiYear ? points[i].at.slice(0, 7) : points[i].at.slice(5, 10)}
            </text>
          ))}
        </svg>

        {hovering && cursor != null && (
          <div
            className="return-tooltip"
            style={flipLeft ? { right: `${100 - cursorXPct + 2}%` } : { left: `${cursorXPct + 2}%` }}
            aria-hidden="true"
          >
            <time>{stamp}</time>
            {lines.map((l, i) => (
              <div key={i}>
                <span>
                  <i style={{ background: l.color }} />
                  {l.label}
                </span>
                <b>{l.values[index] != null ? fmt(l.values[index]!) : '—'}</b>
              </div>
            ))}
          </div>
        )}
      </div>
      <input
        className="return-cursor"
        aria-label="查看历史时点收益"
        type="range"
        min={first}
        max={last}
        value={index}
        aria-valuetext={`${stamp} ${lines.map((l) => `${l.label} ${l.values[index] != null ? fmt(l.values[index]!) : '缺数'}`).join('，')}`}
        onChange={(e) => selectPoint(Number(e.target.value))}
      />
    </figure>
  );
}
