import { useState } from 'react';
import { cash, clock, minute, pct, sign, slot, useLiveData, wall, type Panel, type Row, type Trace } from './live';

export function MinuteChart({ row, panel }: { row: Row; panel: Panel }) {
  const [hover, setHover] = useState<number>();
  const { data, error } = useLiveData<Trace>(`/${row.code}`, panel.sampledAt);
  if (!data || data.day !== panel.day || !panel.asOf) {
    return <div className="ml-wait">{error || '正在读取分时…'}</div>;
  }
  const end = minute(panel.asOf);
  const from = end - panel.span;
  const ticks = data.times.map(minute);
  const stop = ticks.indexOf(end);
  if (stop < 0) {
    return <div className="ml-wait">该分钟分时缺失</div>;
  }
  const points = ticks.slice(0, stop + 1);
  const values = data.prices.slice(0, stop + 1).map((v) => 100 * (v / data.previous - 1));
  const peak = Math.max(0.05, ...values.map(Math.abs));
  const amount = Math.max(1, ...data.amounts.slice(0, stop + 1).map((n) => n ?? 0));
  const x = (t: number) => 57 + slot(t) * 1.78;
  const y = (i: number) => 64 - (values[i] * 54) / peak;
  const path = points.map((t, i) => `${i && t === points[i - 1] + 1 ? 'L' : 'M'}${x(t)} ${y(i).toFixed(2)}`).join(' ');
  const cursor = hover != null && hover <= end ? points.indexOf(hover) : stop;
  const cursorX = cursor >= 0 ? x(points[cursor]) : hover != null ? x(Math.min(hover, end)) : x(points[stop]);
  const cursorXPct = (cursorX / 492) * 100;
  const flipLeft = cursorXPct > 56;

  return (
    <div className="ml-plot">
      <div className="ml-quotes">
        <span>{cursor < 0 ? `${clock(hover!)} 缺数` : data.times[cursor]}</span>
        <b>{cursor < 0 ? '—' : data.prices[cursor]}</b>
        <b className={sign(values[cursor])}>{pct(values[cursor])}</b>
        <span>分钟成交 {cash(data.amounts[cursor])}</span>
      </div>
      <div className="ml-plot-stage">
        <svg
          role="img"
          aria-label={`${row.name}分时涨跌与成交额`}
          viewBox="0 0 492 177"
          preserveAspectRatio="none"
          onMouseLeave={() => setHover(undefined)}
          onMouseMove={(e) => {
            const rect = e.currentTarget.getBoundingClientRect();
            setHover(wall(Math.max(0, Math.min(240, Math.round((((e.clientX - rect.left) / rect.width) * 492 - 57) / 1.78)))));
          }}
        >
          {[10, 64, 118, 153].map((t) => (
            <path key={t} d={`M57 ${t}H485`} stroke="var(--ml-edge)" strokeDasharray={t === 64 ? '4 3' : ''} />
          ))}
          <path d="M270.6 6V153" stroke="var(--ml-edge)" />
          {points.includes(from) && from >= (end > 690 ? 781 : 570) && (
            <rect x={x(from)} width={x(end) - x(from)} y={6} height={147} fill="var(--ml-blue)" opacity=".15" />
          )}
          {points.map(
            (t, i) =>
              data.amounts[i] != null && (
                <path
                  key={t}
                  d={`M${x(t)} 153v-${((data.amounts[i]! / amount) * 30).toFixed(1)}`}
                  strokeWidth="1.5"
                  opacity=".7"
                  stroke={data.prices[i] < (i ? data.prices[i - 1] : data.previous) ? 'var(--ml-down)' : 'var(--ml-up)'}
                />
              )
          )}
          <path d={path} fill="none" stroke="var(--ml-blue)" strokeWidth="1.7" strokeLinejoin="round" />
          {cursor >= 0 && (
            <>
              <path d={`M${x(points[cursor])} 6V153`} stroke="var(--ml-dim)" strokeDasharray="2 3" />
              <circle cx={x(points[cursor])} cy={y(cursor)} r={3.4} fill="var(--ml-blue)" />
            </>
          )}
          <g fill="var(--ml-dim)" fontSize="12">
            <text x="0" y="14">{pct(peak)}</text>
            <text x="0" y="68">0.00%</text>
            <text x="0" y="122">{pct(-peak)}</text>
            <text x="57" y="171">09:30</text>
            <text x="270.6" y="171" textAnchor="middle">11:30 / 13:00</text>
            <text x="486" y="171" textAnchor="end">15:00</text>
          </g>
        </svg>

        {hover != null && (
          <div
            className="ml-tooltip"
            style={flipLeft ? { right: `${100 - cursorXPct + 2}%` } : { left: `${cursorXPct + 2}%` }}
            aria-hidden="true"
          >
            <time>{cursor < 0 ? `${clock(hover)} 缺数` : data.times[cursor]}</time>
            <div><span>价格</span><b>{cursor < 0 ? '—' : data.prices[cursor]}</b></div>
            <div><span>涨跌幅</span><b className={sign(values[cursor])}>{pct(values[cursor])}</b></div>
            <div><span>分钟成交</span><b>{cash(data.amounts[cursor])}</b></div>
          </div>
        )}
      </div>
      {error && <p role="alert">{error}</p>}
    </div>
  );
}
