import { useId } from 'react';

export interface TerminalLine {
  name: string;
  color: string;
  values: (number | null)[];
  dashed?: boolean;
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
}: {
  labels: string[];
  lines: TerminalLine[];
  selected: number;
  onPick: (index: number) => void;
  format: (value: number) => string;
  title: string;
  baseline?: number;
  height?: number;
}) {
  const id = useId();
  const values = lines.flatMap((l) => l.values.filter((v): v is number => v != null && Number.isFinite(v)));
  if (!labels.length || !values.length) {
    return <p className="qt-empty">当前窗口没有可绘制的{title}观测。</p>;
  }
  const min = Math.min(...values, baseline ?? Infinity),
    max = Math.max(...values, baseline ?? -Infinity);
  const x = (i: number) => 53 + (603 * i) / Math.max(1, labels.length - 1);
  const bottom = height - 23;
  const y = (v: number) => max === min ? (12 + bottom) / 2 : bottom - (bottom - 12) * (v - min) / (max - min);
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
            <i style={{ background: l.color }} />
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
                  : Math.max(0, Math.min(labels.length - 1, cursor + (e.key === 'ArrowLeft' ? -1 : 1)))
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
                Math.min(labels.length - 1, Math.round(((point.x - 53) / 603) * (labels.length - 1)))
              )
            );
          }
        }}
      >
        <desc id={id}>方向键切换观测时点</desc>
        {[...new Set([min, (max + min) / 2, max])].map((v) => (
          <g key={v}>
            <line x1="53" x2="656" y1={y(v)} y2={y(v)} stroke="#344756" strokeDasharray="2 4" />
            <text x="47" y={y(v) + 3} textAnchor="end">
              {format(v)}
            </text>
          </g>
        ))}
        {lines.map((l) => {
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
          return (
            <g key={l.name}>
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
        <text x="53" y={height - 4}>
          {labels[0]}
        </text>
        <text x="656" y={height - 4} textAnchor="end">
          {labels[labels.length - 1]}
        </text>
      </svg>
    </figure>
  );
}
