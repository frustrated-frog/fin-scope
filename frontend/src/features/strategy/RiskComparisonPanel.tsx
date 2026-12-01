import { Panel } from './DeskStudy';
import { fmt, pct, riskModels, type RiskComparison, type RiskSource } from './portfolioPlanTypes';

const stages = { actual: '收盘持仓', desired: '约束后目标', target: '预计成交后' } as const;
const sources: Record<RiskSource, string> = {
  market: '市场 · 池内等权',
  industry: '行业共同波动',
  style: '风格 · 五日动量',
  specific: '个股特有',
};
const pp = (v: number | undefined) => (v == null ? '—' : fmt(100 * v) + ' pp');

export function RiskComparisonPanel({ comparison: r, cap }: { comparison: RiskComparison; cap: number }) {
  const keys = Object.keys(stages) as (keyof typeof stages)[];
  const max = Math.max(cap, ...keys.map((k) => r[k]?.vol ?? 0)) * 1.12;
  const targetVol = r.target?.vol;
  const desiredVol = r.desired?.vol;
  const difference = targetVol != null && desiredVol != null ? targetVol - desiredVol : undefined;
  const msg =
    r.model.reason ??
    (r.model.used === 'FACTOR_V1'
      ? '各来源的贡献相加等于组合年化波动。负值表示该来源抵消了部分波动。'
      : '收缩协方差按个股收益估计总波动。切换到多因子模型可查看风险来源。');
  return (
    <div className="pf-forecast">
      <Panel
        title="调仓前后的风险"
        aside={
          <small>
            {riskModels[r.model.used]} · {r.model.window} 日
          </small>
        }
      >
        <div className="pf-risk-stages">
          {keys.map((key) => {
            const value = r[key]?.vol;
            return (
              <div key={key}>
                <span>{stages[key]}</span>
                <strong data-over={value != null && value > cap + 1e-8}>{pct(value ?? null)}</strong>
                <div className="pf-risk-meter" aria-hidden="true">
                  {value != null && <i style={{ width: (value / max) * 100 + '%' }} />}
                  <b style={{ left: (cap / max) * 100 + '%' }} />
                </div>
              </div>
            );
          })}
        </div>
        {difference != null && targetVol != null && (
          <div className="pf-risk-gaps">
            <span>
              执行约束带来的变化{' '}
              <b>
                {difference > 0 ? '+' : ''}
                {pp(difference)}
              </b>
            </span>
            <span>
              {targetVol <= cap ? '预算余量' : '超出预算'} <b>{pp(Math.abs(cap - targetVol))}</b>
            </span>
          </div>
        )}
        <p className="ds-note">
          预计年化波动 · 刻线为预算 {pct(cap)}
          {r.model.members != null && ' · 估计样本 ' + r.model.members + ' 只股票'}
        </p>
      </Panel>
      <Panel title="风险来自哪里" aside={<small>年化波动贡献 · 百分点</small>}>
        {r.model.used === 'FACTOR_V1' && (
          <table className="pf-source-table">
            <thead>
              <tr>
                <th>来源</th>
                {keys.map((k) => (
                  <th key={k}>{stages[k]}</th>
                ))}
                <th>调整变化</th>
              </tr>
            </thead>
            <tbody>
              {(Object.keys(sources) as RiskSource[]).map((source) => {
                const before = r.actual.sources?.[source],
                  after = r.target?.sources?.[source];
                const change = before != null && after != null ? after - before : undefined;
                return (
                  <tr key={source}>
                    <th>
                      <i data-source={source} />
                      {sources[source]}
                    </th>
                    {keys.map((k) => (
                      <td key={k}>{pp(r[k]?.sources?.[source])}</td>
                    ))}
                    <td>
                      {change != null && change > 0 ? '+' : ''}
                      {pp(change)}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
        <p className="ds-note">{msg}</p>
        {r.model.used === 'FACTOR_V1' && (
          <details className="pf-fill-detail">
            <summary>模型口径</summary>
            <p>
              市场因子取决策日股票池中有完整行情的股票等权收益。行业因子衡量相对池内市场的波动，动量因子使用前一收盘已知的五日涨幅，并扣除组内平均暴露。缺少可估计样本的来源显示为横线。
            </p>
          </details>
        )}
      </Panel>
    </div>
  );
}
