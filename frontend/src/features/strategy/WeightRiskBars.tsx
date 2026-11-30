import './WeightRiskBars.css';

type Share = number | null;
export function shareScale(values: Share[]) {
  const observed = values.filter((value): value is number => value !== null && Number.isFinite(value));
  return { min: Math.min(0, ...observed), max: Math.max(1, ...observed) };
}

export function WeightRiskBars({ weight, risk, scale }: { weight: Share; risk: Share; scale: ReturnType<typeof shareScale> }) {
  const span = scale.max - scale.min;
  const zero = -scale.min / span * 100;
  return <div className="weight-risk-bars">
    {([{ title: '资金权重', value: weight }, { title: '风险贡献', value: risk }]).map(({ title, value }) =>
      <div key={title} className="weight-risk-row" title={title} aria-label={title}>
        <span aria-hidden="true"><i className="weight-risk-zero" style={{ left: zero + '%' }}/>
          {value !== null && <i className="weight-risk-value" style={{ left: (zero + Math.min(0, value / span * 100)) + '%',
            width: Math.abs(value) / span * 100 + '%' }} />}</span>
        <b>{value === null ? '—' : (value * 100).toFixed(1) + '%'}</b>
      </div>)}
  </div>;
}
