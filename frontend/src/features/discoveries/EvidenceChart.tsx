import { useState } from 'react';
import { num } from './model';
import type { Plot } from './model';

export function EvidenceChart({ plot }: { plot: Plot }) {
  const [hover, setHover] = useState<number>();
  const { labels, series, unit, bars } = plot;
  const count = labels.length;
  const values = series.flatMap((s) => s.values);
  const low = Math.min(bars || unit === '%' ? 0 : Infinity, ...values);
  const high = Math.max(0, ...values);
  const top = high === low ? high + 1 : high;
  const gap = top - low;
  const x = (i: number) => (bars ? ((i + 0.5) * 640) / count : (i * 640) / Math.max(1, count - 1));
  const y = (v: number) => 8 + ((top - v) * 136) / gap;
  const index = Math.min(hover ?? count - 1, count - 1);
  const multiYear = labels[0]?.slice(0, 4) !== labels[count - 1]?.slice(0, 4);
  const digits = gap > 100 && unit !== ' pp' && values.every(Number.isInteger) ? 0 : 2;
  const ticks = [top, (top + low) / 2, low];
  const shown = Math.min(count, 5);
  const points = Array.from({ length: shown }, (_, i) => Math.round((i * (count - 1)) / Math.max(1, shown - 1)));
  const cursorXPct = (x(index) / 640) * 100;
  const flipLeft = cursorXPct > 58;

  return (
    <div className="fd-chart">
      <div className="fd-legend">
        {series.map((s, i) => (
          <span key={s.name} data-line={i}>
            {s.name} <b>{num(s.values[index], unit, digits)}</b>
          </span>
        ))}
        <time>{labels[index]}</time>
      </div>
      <div className="fd-frame">
        <div className="fd-axis">
          {ticks.map((v, i) => (
            <span key={i}>{num(v, unit, digits)}</span>
          ))}
        </div>
        <div className="fd-field">
          <div className="fd-field-stage">
            <svg
              viewBox="0 0 640 152"
              preserveAspectRatio="none"
              aria-label={`${series.map((s) => s.name).join('与')}变化`}
              role="img"
              onMouseMove={(event) => {
                const box = event.currentTarget.getBoundingClientRect();
                const t = (event.clientX - box.left) / box.width;
                const next = Math.max(0, Math.min(count - 1, bars ? Math.floor(t * count) : Math.round(t * (count - 1))));
                setHover(next);
              }}
              onMouseLeave={() => setHover(undefined)}
            >
              {ticks.map((v, i) => (
                <line key={i} x1={0} x2={640} y1={y(v)} y2={y(v)} className="fd-gridline" />
              ))}
              <line x1={0} x2={640} y1={y(0)} y2={y(0)} className="fd-zero" />
              {series.map((s, k) => (
                <g key={s.name} data-line={k}>
                  {bars ? (
                    s.values.map((value, i) => {
                      const width = Math.min(65, 400 / count);
                      return (
                        <rect
                          key={i}
                          x={x(i) - width / 2}
                          width={width}
                          y={Math.min(y(value), y(0))}
                          rx={2}
                          height={Math.max(1, Math.abs(y(value) - y(0)))}
                          opacity={i === index ? 1 : 0.75}
                          fill={
                            low < 0 || unit === '亿' || unit === '%'
                              ? value > 0
                                ? 'var(--color-up)'
                                : value < 0
                                  ? 'var(--color-down)'
                                  : 'var(--muted)'
                              : 'currentColor'
                          }
                        />
                      );
                    })
                  ) : (
                    <>
                      <polyline
                        points={s.values.map((v, i) => `${x(i)},${y(v)}`).join(' ')}
                        stroke="currentColor"
                        strokeWidth={2.4}
                        vectorEffect="non-scaling-stroke"
                        fill="none"
                        strokeLinejoin="round"
                      />
                      <circle cx={x(index)} cy={y(s.values[index])} r={4} fill="currentColor" />
                    </>
                  )}
                </g>
              ))}
              {hover != null && <line x1={x(index)} x2={x(index)} y1={0} y2={150} className="fd-cursor" />}
            </svg>

            {hover != null && (
              <div
                className="fd-tooltip"
                style={flipLeft ? { right: `${100 - cursorXPct + 2}%` } : { left: `${cursorXPct + 2}%` }}
                aria-hidden="true"
              >
                <time>{labels[index]}</time>
                {series.map((s, i) => (
                  <div key={s.name} data-line={i}>
                    <span><i />{s.name}</span>
                    <b>{num(s.values[index], unit, digits)}</b>
                  </div>
                ))}
              </div>
            )}
          </div>
          <div className="fd-dates">
            {points.map((i) => (
              <span key={i} style={{ left: `${x(i) / 6.4}%` }}>
                {multiYear ? labels[i].slice(0, 7) : labels[i].slice(5)}
              </span>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
