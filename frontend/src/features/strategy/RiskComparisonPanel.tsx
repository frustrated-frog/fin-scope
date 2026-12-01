import { FactorMatrix } from './FactorMatrix';
import { Panel } from './DeskStudy';
import { fmt, pct, riskModels, styleFactors, type StyleFactor, type RiskComparison, type RiskSource } from './portfolioPlanTypes';

const stages = { actual: '收盘持仓', desired: '约束后目标', target: '预计成交后' } as const;
const legacySources = {
  market: '市场 · 池内等权',
  industry: '行业共同波动',
  style: '风格 · 五日动量',
  specific: '个股特有',
};
const pp = (v: number | undefined) => (v == null ? '—' : fmt(100 * v) + ' pp');

export function RiskComparisonPanel({ comparison: r, cap, name }: { comparison: RiskComparison; cap: number; name: (code: string) => string }) {
  const six = r.model.used === 'STYLE6_V1';
  const decomposed = six || r.model.used === 'FACTOR_V1';
  const sources: Partial<Record<RiskSource, string>> = six ? { ...styleFactors, specific: '个股特有' } : legacySources;
  const styles = r.model.components?.filter((k): k is StyleFactor => k in styleFactors) ?? [];
  const stock = r.model.stockCov;
  const annualVariance = (value: number) => fmt(value * 252 * 10000, 1);
  const keys = Object.keys(stages) as (keyof typeof stages)[];
  const max = Math.max(cap, ...keys.map((k) => r[k]?.vol ?? 0)) * 1.12;
  const targetVol = r.target?.vol;
  const desiredVol = r.desired?.vol;
  const difference = targetVol != null && desiredVol != null ? targetVol - desiredVol : undefined;
  const msg =
    r.model.reason ??
    (decomposed
      ? '各来源的贡献相加等于组合年化波动。负值表示该来源抵消了部分波动。'
      : '当前模型按股票收益直接估计组合波动。选择六因子风险模型可拆分各因子和个股特有风险。');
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
          {r.model.first && ' · ' + r.model.first + ' 至 ' + r.model.day}
          {r.model.observations != null && ' · ' + r.model.observations + ' 个有效日'}
          {r.model.decay != null && ' · 衰减系数 ' + r.model.decay}
          {r.model.shrinkage != null && ' · 收缩强度 ' + pct(r.model.shrinkage)}
          {r.model.members != null && ' · 估计样本 ' + r.model.members + ' 只股票'}
        </p>
        {r.actual.vol == null && <p className="ds-note">部分收盘持仓缺少完整收益窗口，调仓前风险和对应变化暂缺。</p>}
      </Panel>
      <Panel title="风险来自哪里" aside={<small>年化波动贡献 · 百分点</small>}>
        {decomposed && (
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
      {six && styles.length > 0 && (
        <Panel title="组合因子暴露" aside={<small>每单位因子收益的敏感度 β</small>}>
          <table className="pf-source-table">
            <thead><tr><th>因子</th>{keys.map((k) => <th key={k}>{stages[k]}</th>)}<th>净变化</th></tr></thead>
            <tbody>{styles.map((s) => {
              const start = r.actual.exposure?.[s], end = r.target?.exposure?.[s];
              return <tr key={s}><th scope="row">{styleFactors[s]}</th>
                {keys.map((k) => <td key={k}>{fmt(r[k]?.exposure?.[s] ?? null)}</td>)}
                <td>{fmt(start != null && end != null ? end - start : null)}</td></tr>;
            })}</tbody>
          </table>
          <p className="ds-note">正值表示同向暴露，负值表示反向暴露。组合暴露按各股票占总权益的权重加总。</p>
        </Panel>
      )}
      {six && r.model.factorCov && <Panel title="六因子协方差" aside={<small>年化 · 百分点²</small>}>
        <FactorMatrix label="因子" columns={styles.map((s) => styleFactors[s])} rows={styles.map((s) => styleFactors[s])}
          values={r.model.factorCov} format={annualVariance} />
        <p className="ds-note">因子库 {r.model.factorVersion} · 对角线为各因子方差。负协方差表示两项收益倾向反向变化。</p>
      </Panel>}
      {stock && <Panel title="股票协方差" aside={<small>主要持仓与目标 · 年化百分点²</small>}>
        <FactorMatrix label="股票" columns={stock.codes.map(name)} rows={stock.codes.map(name)} values={stock.values} format={annualVariance} />
        <p className="ds-note">按收盘仓位与策略目标权重中的较大值排序，最多展示 8 只。</p>
      </Panel>}
    </div>
  );
}
