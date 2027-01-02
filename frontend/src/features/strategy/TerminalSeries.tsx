import { useId } from 'react';

export interface TerminalLine {
  name: string;
  color: string;
  values: (number | null)[];
  dashed?: boolean;
  area?: boolean;
  signedColumns?: boolean;
}

function columnColor(value: number | null) {
  if (!value) {
    return 'var(--st-muted)';
  }
  return value > 0 ? 'var(--st-up)' : 'var(--st-down)';
}

export function TerminalSeries({
  labels,
  lines,
  selected,
  onPick,
  format,
  title,
  baseline,
  height = 115,
  columns = false,
}: {
  labels: string[];
  lines: TerminalLine[];
  selected: number;
  onPick: (index: number) => void;
  format: (value: number) => string;
  title: string;
  baseline?: number;
  height?: number;
  columns?: boolean;
}) {
  const id = useId();
  const values = lines.flatMap((l) => l.values.filter((v): v is number => v != null && Number.isFinite(v)));
  if (!labels.length || !values.length) {
    return <p className="qt-empty">当前窗口没有可绘制的{title}观测。</p>;
  }
  const min = Math.min(...values, columns ? 0 : (baseline ?? Infinity)),
    max = Math.max(...values, columns ? 0 : (baseline ?? -Infinity));
  const ticks = [...new Set([min, (max + min) / 2, max])];
  const maxTickChars = Math.max(...ticks.map((v) => format(v).length), 4);
  const leftPad = Math.max(58, Math.min(104, Math.ceil(maxTickChars * 6.8) + 14));
  const rightEdge = 658;
  const plotWidth = rightEdge - leftPad;
  const centered = columns && lines.length === 1 && lines[0].signedColumns;
  const spacing = plotWidth / Math.max(1, centered ? labels.length : labels.length - 1);
  const x = (i: number) => leftPad + spacing * (i + (centered ? 0.5 : 0));
  const bottom = height - 23;
  const y = (v: number) =>
    max === min ? (12 + bottom) / 2 : bottom - ((bottom - 12) * (v - min)) / (max - min);
  const cursor = Math.max(0, Math.min(labels.length - 1, selected));
  return (
    <figure className="qt-series">
      <figcaption>
        <b>{title}</b>
        <time>{labels[cursor]}</time>
      </figcaption>
      <div className="qt-legend">
        {lines.map((l) => (
          <span key={l.name}>
            <i style={{ background: l.signedColumns ? columnColor(l.values[cursor]) : l.color }} />
            {l.name}
            <b>{l.values[cursor] == null ? '—' : format(l.values[cursor]!)}</b>
          </span>
        ))}
      </div>
      <svg
        viewBox={`0 0 670 ${height}`}
        tabIndex={0}
        role="slider"
        aria-label={title + '的观测时点'}
        aria-valuemin={1}
        aria-valuemax={labels.length}
        aria-valuenow={cursor + 1}
        aria-valuetext={labels[cursor]}
        aria-describedby={id}
        onKeyDown={(e) => {
          if (['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) {
            e.preventDefault();
            onPick(
              e.key === 'Home'
                ? 0
                : e.key === 'End'
                  ? labels.length - 1
                  : Math.max(0, Math.min(labels.length - 1, cursor + (e.key === 'ArrowLeft' ? -1 : 1))),
            );
          }
        }}
        onPointerMove={(e) => {
          const svg = e.currentTarget,
            matrix = svg.getScreenCTM();
          if (matrix) {
            const point = new DOMPoint(e.clientX, e.clientY).matrixTransform(matrix.inverse());
            onPick(
              Math.max(
                0,
                Math.min(labels.length - 1, Math.round((point.x - leftPad) / spacing - (centered ? 0.5 : 0))),
              ),
            );
          }
        }}
      >
        <desc id={id}>方向键切换观测时点</desc>
        {ticks.map((v) => (
          <g key={v}>
            <line x1={leftPad} x2={rightEdge} y1={y(v)} y2={y(v)} stroke="#344756" strokeDasharray="2 4" />
            <text x={leftPad - 7} y={y(v) + 3} textAnchor="end">
              {format(v)}
            </text>
          </g>
        ))}
        {columns && <line x1={leftPad} x2={rightEdge} y1={y(0)} y2={y(0)} stroke="#718491" />}
        {lines.map((l, lineIndex) => {
          if (columns) {
            const width = Math.min(centered ? 34 : 7, 400 / (labels.length * lines.length));
            const offset = (lineIndex - (lines.length - 1) / 2) * (width + 1);
            return (
              <g key={l.name} fill={l.color}>
                {l.values.map((v, i) =>
                  v == null || (l.signedColumns && v === 0) ? null : (
                    <rect
                      key={i}
                      fill={l.signedColumns ? columnColor(v) : undefined}
                      stroke={l.signedColumns && i === cursor ? 'var(--st-ink)' : undefined}
                      x={x(i) + offset - width / 2}
                      y={Math.min(y(0), y(v))}
                      width={width}
                      height={Math.max(1, Math.abs(y(v) - y(0)))}
                      opacity={i === cursor ? 1 : 0.82}
                    />
                  ),
                )}
              </g>
            );
          }
          let move = true;
          const path = l.values
            .map((v, i) => {
              if (v == null) {
                move = true;
                return '';
              }
              const segment = (move ? 'M' : 'L') + x(i).toFixed(1) + ' ' + y(v).toFixed(1);
              move = false;
              return segment;
            })
            .join(' ');
          const gradient = id + '-area-' + lineIndex;
          return (
            <g key={l.name}>
              {l.area && l.values.length > 1 && l.values.every(v => v != null) && <>
                <defs>
                  <linearGradient id={gradient} x1="0" y1="0" x2="0" y2="1">
                    <stop stopColor={l.color} stopOpacity=".22" />
                    <stop offset="1" stopColor={l.color} stopOpacity=".01" />
                  </linearGradient>
                </defs>
                <path d={path + ' L' + x(l.values.length - 1) + ' ' + bottom + ' L' + x(0) + ' ' + bottom + ' Z'}
                  fill={'url(#' + gradient + ')'} />
              </>}
              <path
                d={path}
                fill="none"
                stroke={l.color}
                strokeWidth="2"
                strokeDasharray={l.dashed ? '5 3' : undefined}
              />
              {l.values[cursor] != null && (
                <circle cx={x(cursor)} cy={y(l.values[cursor]!)} r="3" fill={l.color} />
              )}
            </g>
          );
        })}
        <line x1={x(cursor)} x2={x(cursor)} y1="8" y2={bottom + 2} stroke="#9eb4c4" strokeDasharray="3 3" />
        <text x={labels.length === 1 ? (leftPad + rightEdge) / 2 : leftPad} y={height - 4}
          textAnchor={labels.length === 1 ? 'middle' : 'start'}>
          {labels[0]}
        </text>
        {labels.length > 1 && <text x={rightEdge} y={height - 4} textAnchor="end">
          {labels[labels.length - 1]}
        </text>}
      </svg>
    </figure>
  );
}
