export function Value({ n, unit = 'bp' }: { n?: number | null; unit?: 'bp' | 'rate' | 'cash' | 'ic' }) {
  if (n == null) {
    return <span className="mt-null" title="缺少有效截面、分数或收益无差异，或没有匹配买入">—</span>;
  }
  const digits = unit === 'ic' ? 3 : 2;
  const scale = unit === 'bp' ? 10000 : unit === 'rate' ? 100 : 1;
  const value = Number((n * scale).toFixed(digits)) || 0;
  return <span className={value > 0 ? 'positive' : value < 0 ? 'negative' : ''}>
    {value > 0 ? '+' : ''}{value.toFixed(digits)}{unit === 'rate' ? '%' : ''}
  </span>;
}
