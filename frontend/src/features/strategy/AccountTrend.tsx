import { useId } from 'react';

export function AccountTrend({ values }: { values: { at: string; equity: number }[] }) {
  const gradId = useId();
  if (values.length < 2) {
    return null;
  }
  const equities = values.map((point) => point.equity);
  const low = Math.min(...equities);
  const high = Math.max(...equities);
  const delta = equities[equities.length - 1] - equities[0];
  const sign = Math.abs(delta) < 1e-6 ? 0 : Math.sign(delta);
  const stroke =
    sign > 0
      ? 'var(--color-up, #f47174)'
      : sign < 0
        ? 'var(--color-down, #34c77b)'
        : 'var(--muted, #8ea6bd)';
  const coords = equities.map((value, index) => ({
    x: 2 + (index * 62) / (equities.length - 1),
    y: high === low ? 12 : 21 - ((value - low) * 18) / (high - low),
  }));
  const points = coords.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ');
  const area =
    `M ${coords[0].x.toFixed(1)},23 ` +
    coords.map((p) => `L ${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ') +
    ` L ${coords[coords.length - 1].x.toFixed(1)},23 Z`;
  const last = coords[coords.length - 1];
  const label =
    values[0].at.slice(0, 10) +
    ' 至 ' +
    values[values.length - 1].at.slice(0, 10) +
    ' · ' +
    values.length +
    ' 次日末估值';

  return (
    <svg className="qt-spark" viewBox="0 0 68 24" role="img" aria-label={label} data-sign={sign}>
      <title>{label}</title>
      <defs>
        <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={stroke} stopOpacity="0.28" />
          <stop offset="100%" stopColor={stroke} stopOpacity="0" />
        </linearGradient>
      </defs>
      <path d={area} fill={`url(#${gradId})`} />
      <polyline points={points} fill="none" stroke={stroke} strokeWidth="1.65" strokeLinejoin="round" strokeLinecap="round" />
      <circle cx={last.x} cy={last.y} r="2" fill={stroke} />
    </svg>
  );
}
