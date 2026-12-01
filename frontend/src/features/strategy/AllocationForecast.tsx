import { useRef } from 'react';

const models = {
  HISTORICAL: '历史均值',
  SHRUNK: '收缩均值',
  FACTOR: '六因子隐含收益',
  BLACK_LITTERMAN: 'Black–Litterman',
} as const;
type Model = keyof typeof models;
type View = { asset: string; relativeTo: string | null; periodReturn: number; confidence: number };
export type Forecast = {
  model: Model;
  prior: 'REFERENCE' | 'MARKET_CAP';
  horizon: number;
  aversion: number;
  uncertainty: number;
  views: (View & { id: number })[];
};
export const defaultForecast: Forecast = {
  model: 'SHRUNK',
  prior: 'REFERENCE',
  horizon: 63,
  aversion: 3,
  uncertainty: 1,
  views: [],
};
type Target = { weights: number[]; annualVol: number; turnover: number };
type Scenario = {
  annual?: number[];
  reason?: string;
  target?: Target;
  netHorizonReturn?: number;
  prior?: number[];
  priorTarget?: Target;
  priorReason?: string;
  shrinkage?: number;
};
export type ForecastReport = { model: Model; horizon: number; scenarios: Record<Model, Scenario> };
const order = Object.keys(models) as Model[];
const percent = (value: number | undefined, digits = 2) =>
  value == null ? '—' : (100 * value).toFixed(digits) + '%';
const change = (after?: number, before?: number) => {
  if (after == null || before == null) {
    return '—';
  }
  const pp = (after - before) * 100;
  return (pp > 0.005 ? '+' : '') + (Math.abs(pp) < 0.005 ? '0.00' : pp.toFixed(2)) + ' 个百分点';
};

export function ForecastInputs({
  value,
  update,
  assets,
  names,
  stock,
  robust,
}: {
  value: Forecast;
  update: (v: Forecast) => void;
  assets: { key: string }[];
  names: Record<string, string>;
  stock: boolean;
  robust: boolean;
}) {
  const sequence = useRef(0);
  const set = (patch: Partial<Forecast>) => update({ ...value, ...patch });
  const edit = (id: number, patch: Partial<View>) => {
    set({
      views: value.views.map((v) => {
        if (v.id !== id) {
          return v;
        }
        const next = { ...v, ...patch };
        return { ...next, relativeTo: next.relativeTo === next.asset ? null : next.relativeTo };
      }),
    });
  };
  return (
    <section className="pa-forecast-form">
      <h4>收益模型与投资观点</h4>
      <div className="pa-fields">
        <label>
          主分析模型
          <select value={value.model} onChange={(e) => set({ model: e.target.value as Model })}>
            {order.map((k) => (
              <option key={k} value={k}>
                {models[k]}
              </option>
            ))}
          </select>
        </label>
        <label>
          持有期限（交易日）
          <input
            type="number"
            required
            min={1}
            max={252}
            value={value.horizon}
            onChange={(e) => set({ horizon: Number(e.target.value) })}
          />
        </label>
        <label>
          风险厌恶系数
          <input
            type="number"
            required
            min=".001"
            max={50}
            step="any"
            value={value.aversion}
            onChange={(e) => set({ aversion: Number(e.target.value) })}
          />
        </label>
        <label>
          观点融合的先验
          <select value={value.prior} onChange={(e) => set({ prior: e.target.value as Forecast['prior'] })}>
            <option value="REFERENCE">参考组合权重</option>
            {stock && <option value="MARKET_CAP">股票归档市值权重</option>}
          </select>
        </label>
        {robust && (
          <label>
            估计误差倍数
            <input
              type="number"
              required
              min={0}
              max={5}
              step="any"
              value={value.uncertainty}
              onChange={(e) => set({ uncertainty: Number(e.target.value) })}
            />
          </label>
        )}
      </div>
      {value.views.map((v) => (
        <div key={v.id} className="pa-view pa-fields">
          <label>
            观点标的
            <select value={v.asset} onChange={(e) => edit(v.id, { asset: e.target.value })}>
              {assets.map((a) => (
                <option key={a.key} value={a.key}>
                  {names[a.key]}
                </option>
              ))}
            </select>
          </label>
          <label>
            比较对象
            <select
              value={v.relativeTo ?? ''}
              onChange={(e) => edit(v.id, { relativeTo: e.target.value || null })}
            >
              <option value="">绝对收益</option>
              {assets
                .filter((a) => a.key !== v.asset)
                .map((a) => (
                  <option key={a.key} value={a.key}>
                    相对{names[a.key]}
                  </option>
                ))}
            </select>
          </label>
          <label>
            {v.relativeTo ? '期内收益差（百分点）' : '期内收益（%）'}
            <input
              type="number"
              required
              min={-100}
              max={200}
              step="any"
              defaultValue={v.periodReturn * 100}
              onChange={(e) => edit(v.id, { periodReturn: Number(e.target.value) / 100 })}
            />
          </label>
          <label>
            观点置信度（%）
            <input
              type="number"
              required
              min={0}
              max={100}
              step="any"
              defaultValue={v.confidence * 100}
              onChange={(e) => edit(v.id, { confidence: Number(e.target.value) / 100 })}
            />
          </label>
          <button type="button" onClick={() => set({ views: value.views.filter((row) => row.id !== v.id) })}>
            移除观点
          </button>
        </div>
      ))}
      <div className="pa-view-actions">
        <button
          type="button"
          disabled={!assets.length || value.views.length >= 8}
          onClick={() =>
            set({
              views: [
                ...value.views,
                {
                  id: ++sequence.current,
                  asset: assets[0].key,
                  relativeTo: null,
                  periodReturn: 0,
                  confidence: 0.5,
                },
              ],
            })
          }
        >
          ＋ 添加投资观点
        </button>
        <small>观点用于 Black–Litterman。留空时使用均衡先验，置信度越高，估计越接近输入的观点。</small>
      </div>
    </section>
  );
}

export function ForecastComparison({
  report,
  labels,
  factorDays,
  assetDays,
}: {
  report: ForecastReport;
  labels: string[];
  factorDays?: number;
  assetDays?: number;
}) {
  const { scenarios, model, horizon } = report;
  const bl = scenarios.BLACK_LITTERMAN;
  const metrics: [string, (s: Scenario) => number | undefined][] = [
    [horizon + ' 日预计净收益', (s) => s.netHorizonReturn],
    ['目标组合年化波动', (s) => s.target?.annualVol],
    ['预计单边换手', (s) => s.target?.turnover],
  ];
  return (
    <section className="pa-models">
      <header>
        <h4>收益估计与目标仓位</h4>
        <small>持有 {horizon} 个交易日</small>
      </header>
      <div className="pa-scroll">
        <table aria-label="四种收益估计与目标仓位比较">
          <thead>
            <tr>
              <th scope="col">配置对象</th>
              {order.map((k) => (
                <th key={k} scope="col" className={k === model ? 'pa-primary-model' : ''}>
                  {models[k]}
                  {k === model && <small>主分析模型</small>}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {labels.map((name, i) => (
              <tr key={i}>
                <th scope="row">
                  {name}
                  <small>预计年收益 / 目标仓位</small>
                </th>
                {order.map((k) => (
                  <td key={k} className={k === model ? 'pa-primary-model' : ''}>
                    <strong>{percent(scenarios[k].annual?.[i])}</strong>
                    <small className="pa-weight-cell">
                      {scenarios[k].target && (
                        <i aria-hidden="true">
                          <i style={{ width: percent(scenarios[k].target?.weights[i]) }} />
                        </i>
                      )}
                      {percent(scenarios[k].target?.weights[i], 1)}
                    </small>
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
          <tfoot>
            {metrics.map(([name, read]) => (
              <tr key={name}>
                <th scope="row">{name}</th>
                {order.map((k) => (
                  <td key={k} className={k === model ? 'pa-primary-model' : ''}>
                    {percent(read(scenarios[k]))}
                  </td>
                ))}
              </tr>
            ))}
          </tfoot>
        </table>
      </div>
      <p>
        四列共用收益日期、协方差与交易约束。期内净收益按预期年收益折算，扣除一次调仓费。
        {assetDays != null &&
          factorDays != null &&
          '资产共同 ' + assetDays + ' 日，六因子匹配 ' + factorDays + ' 日。'}
        {scenarios.SHRUNK.shrinkage != null &&
          '均值向横截面平均值收缩 ' + percent(scenarios.SHRUNK.shrinkage, 1) + '。'}
      </p>
      {order
        .filter((k) => scenarios[k].reason)
        .map((k) => (
          <p className="pa-notice" key={k}>
            <b>{models[k]}　</b>
            {scenarios[k].reason}
          </p>
        ))}
      {bl.prior && (
        <details open={model === 'BLACK_LITTERMAN' || undefined}>
          <summary>投资观点怎样改变仓位</summary>
          <div className="pa-scroll">
            <table aria-label="观点加入前后比较">
              <thead>
                <tr>
                  {['配置对象', '先验年收益', '融入观点后', '无观点仓位', '有观点仓位', '仓位变化'].map(
                    (label) => (
                      <th key={label}>{label}</th>
                    ),
                  )}
                </tr>
              </thead>
              <tbody>
                {labels.map((name, i) => (
                  <tr key={i}>
                    <th scope="row">{name}</th>
                    <td>{percent(bl.prior?.[i])}</td>
                    <td>{percent(bl.annual?.[i])}</td>
                    <td>{percent(bl.priorTarget?.weights[i], 1)}</td>
                    <td>{percent(bl.target?.weights[i], 1)}</td>
                    <td>{change(bl.target?.weights[i], bl.priorTarget?.weights[i])}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {bl.priorReason && <p>{bl.priorReason}</p>}
        </details>
      )}
    </section>
  );
}
