export function AccountTrend({ values }: { values: { at: string; equity: number }[] }) {
  if (values.length < 2) {
    return null;
  }
  const equities = values.map(point => point.equity);
  const low = Math.min(...equities);
  const high = Math.max(...equities);
  const points = equities.map((value, index) => {
    const x = 1 + index * 66 / (equities.length - 1);
    const y = high === low ? 12 : 22 - (value - low) * 20 / (high - low);
    return x + ',' + y;
  }).join(' ');
  const label = values[0].at.slice(0, 10) + ' 至 ' + values[values.length - 1].at.slice(0, 10) + ' · ' + values.length + ' 次日末估值';
  return <svg className="qt-spark" viewBox="0 0 68 24" role="img" aria-label={label}>
    <title>{label}</title>
    <polyline points={points} fill="none" stroke="currentColor" strokeWidth="1.6" />
  </svg>;
}
