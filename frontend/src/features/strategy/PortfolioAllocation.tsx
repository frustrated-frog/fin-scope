import { shareScale, WeightRiskBars } from './WeightRiskBars';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { api } from '../../shared/api/client';
import { defaultForecast, ForecastInputs, ForecastComparison, type ForecastReport } from './AllocationForecast';
import './PortfolioAllocation.css';

type Source = 'STOCK' | 'HISTORY' | 'FORWARD';
type Asset = { key: string; weight: number; budget: number };
type Point = { annualVol: number; annualReturn: number };
type Allocation = Point & {
  weights: number[];
  cash: number;
  riskShares: number[] | null;
  turnover: number;
  cost: number;
};
type Coverage = {
  count: number;
  first: string | null;
  last: string | null;
  assetDays?: number;
  factorDays?: number;
  assets: { key: string; count: number; sector?: string; basis: string[] }[];
};
type Result = { coverage: Coverage; forecast?: ForecastReport } & (
  | { state: 'UNAVAILABLE' | 'INSUFFICIENT_DATA'; message: string }
  | {
      state: 'READY';
      reference: Allocation;
      target: Allocation;
      frontier: Point[];
      budgets: number[];
      correlation: (number | null)[][];
      active: { kind: string; index?: number; sector?: string }[];
    }
);
const methods = {
  MAX_UTILITY: '均值－方差效用',
  ROBUST_UTILITY: '稳健效用',
  MIN_VARIANCE: '最小方差',
  TARGET_RETURN: '目标收益',
  MAX_SHARPE: '最大夏普',
  RISK_BUDGET: '风险预算',
};
const pct = (n: number | null, places = 1) => (n == null ? '—' : (n * 100).toFixed(places) + '%');
const today = () => new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai' }).format(new Date());

function Frontier({ points, before, after }: { points: Point[]; before: Point; after: Point }) {
  const all = [...points, before, after];
  const range = (key: keyof Point) => {
    const values = all.map((p) => p[key]);
    const low = Math.min(...values),
      high = Math.max(...values);
    const pad = Math.max((high - low) * 0.13, 0.001);
    return [key === 'annualVol' ? Math.max(0, low - pad) : low - pad, high + pad];
  };
  const [x0, x1] = range('annualVol'),
    [y0, y1] = range('annualReturn');
  const x = (v: number) => 70 + ((v - x0) * 320) / (x1 - x0);
  const y = (v: number) => 150 - ((v - y0) * 115) / (y1 - y0);
  return (
    <figure className="pa-frontier">
      <figcaption>
        <strong>有效前沿</strong>
        <span>预期年化收益</span>
      </figcaption>
      <svg viewBox="0 0 420 193" role="img" aria-label="有效前沿与参考、目标配置的年化收益和波动对照">
        {[0, 0.5, 1].map((t) => {
          const vx = x0 + t * (x1 - x0),
            vy = y0 + t * (y1 - y0);
          return (
            <g key={t}>
              <line x1="70" x2="390" y1={y(vy)} y2={y(vy)} />
              <text x="62" y={y(vy) + 4} textAnchor="end">
                {pct(vy)}
              </text>
              <text x={x(vx)} y="168" textAnchor="middle">
                {pct(vx)}
              </text>
            </g>
          );
        })}
        <polyline points={points.map((p) => x(p.annualVol) + ',' + y(p.annualReturn)).join(' ')} fill="none" />
        {points.map((p, i) => (
          <circle key={i} cx={x(p.annualVol)} cy={y(p.annualReturn)} r="2.4">
            <title>{'波动 ' + pct(p.annualVol) + ' · 收益 ' + pct(p.annualReturn)}</title>
          </circle>
        ))}
        <circle className="pa-before" cx={x(before.annualVol)} cy={y(before.annualReturn)} r="6.5" />
        <circle className="pa-after" cx={x(after.annualVol)} cy={y(after.annualReturn)} r="4" />
        <text x="390" y="189" textAnchor="end">
          年化波动 →
        </text>
      </svg>
      <small>
        <i className="pa-dot pa-ref" />
        参考收益 {pct(before.annualReturn, 2)} <i className="pa-dot" />
        目标组合收益 {pct(after.annualReturn, 2)}
      </small>
    </figure>
  );
}

function AllocationReport({
  result,
  names,
  riskBudget,
}: {
  result: Result;
  names: Record<string, string>;
  riskBudget: boolean;
}) {
  const { coverage } = result;
  const scale = shareScale(
    result.state === 'READY' ? [...result.target.weights, ...(result.target.riskShares ?? [])] : [],
  );
  const label = (i: number) => names[coverage.assets[i].key] ?? '未命名标的';
  return (
    <div className="pa-result" aria-live="polite">
      <header>
        <h4>配置结果</h4>
        <span>
          {coverage.first && coverage.last ? coverage.first + ' — ' + coverage.last + ' · ' : ''}共同样本{' '}
          {coverage.count} 日
        </span>
      </header>
      {result.forecast && (
        <ForecastComparison
          report={result.forecast}
          labels={coverage.assets.map((_, i) => label(i))}
          factorDays={coverage.factorDays}
          assetDays={coverage.assetDays}
        />
      )}
      {result.state !== 'READY' ? (
        <p className="pa-notice">{result.message}</p>
      ) : (
        <>
          <div className="pa-metrics">
            <div>
              <small>年化波动</small>
              <strong>{pct(result.target.annualVol, 2)}</strong>
              <span>参考 {pct(result.reference.annualVol, 2)}</span>
            </div>
            <div>
              <small>目标现金</small>
              <strong>{pct(result.target.cash)}</strong>
              <span>参考 {pct(result.reference.cash)}</span>
            </div>
            <div>
              <small>单边换手</small>
              <strong>{pct(result.target.turnover)}</strong>
              <span>含现金权重变化</span>
            </div>
            <div>
              <small>预计调仓费用 / 净资产</small>
              <strong>{pct(result.target.cost, 3)}</strong>
              <span>按本次买卖金额估算</span>
            </div>
          </div>
          <div className="pa-comparison">
            <Frontier points={result.frontier} before={result.reference} after={result.target} />
            <div className="pa-weights">
              <h4>资金与风险</h4>
              <table>
                <thead>
                  <tr>
                    <th>配置对象</th>
                    <th>参考</th>
                    <th>目标资金权重 / 风险贡献</th>
                    {riskBudget && <th>风险预算</th>}
                  </tr>
                </thead>
                <tbody>
                  {coverage.assets.map((a, i) => (
                    <tr key={a.key}>
                      <th>
                        {label(i)}
                        {a.sector && <small>{a.sector}</small>}
                      </th>
                      <td>{pct(result.reference.weights[i])}</td>
                      <td>
                        <WeightRiskBars
                          weight={result.target.weights[i]}
                          risk={result.target.riskShares?.[i] ?? null}
                          scale={scale}
                        />
                      </td>
                      {riskBudget && <td>{pct(result.budgets[i])}</td>}
                    </tr>
                  ))}
                </tbody>
              </table>
              <p>
                {result.active.length
                  ? '达到上限的约束 · ' +
                    result.active
                      .map((c) =>
                        c.kind === 'CAP'
                          ? label(c.index!) + '权重'
                          : c.kind === 'SECTOR'
                            ? c.sector + '行业'
                            : '单边换手',
                      )
                      .join('、')
                  : '当前配置未触及单项、行业或换手上限。'}
              </p>
              {riskBudget && <p>在可行范围内拟合风险预算。对照最后两列可查看偏差。</p>}
            </div>
          </div>
          <details>
            <summary>查看相关性矩阵</summary>
            <div className="pa-scroll">
              <table>
                <thead>
                  <tr>
                    <th>相关系数</th>
                    {coverage.assets.map((a, i) => (
                      <th key={a.key}>{label(i)}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {result.correlation.map((row, i) => (
                    <tr key={i}>
                      <th>{label(i)}</th>
                      {row.map((v, j) => (
                        <td
                          key={j}
                          style={{
                            background:
                              v == null
                                ? undefined
                                : `rgba(${v >= 0 ? '60,171,164' : '117,118,187'},${Math.abs(v) * 0.23})`,
                          }}
                        >
                          {v?.toFixed(2) ?? '—'}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        </>
      )}
      <details>
        <summary>样本与计算口径</summary>
        <p>
          只取全部标的起止日均相同的连续收盘收益。图中年化收益采用主分析模型的算术估计，现金收益按零计。有效前沿使用本次约束和固定的预留现金比例。参考点按输入权重单独标出。本次调仓费用按买卖总额估算。
        </p>
        {result.forecast && (
          <p>
            历史均值按日收益算术平均后年化。收缩均值将各项估计拉向共同平均值。
            六因子估计以因子暴露乘同期风格溢价，再加无风险利率。Black–Litterman
            从参考权重或市值权重反推均衡收益，再融入投资观点。
          </p>
        )}
        {coverage.assets.map((a, i) => (
          <span className="pa-source" key={a.key}>
            {label(i)} · {a.count} 日 ·{' '}
            {a.basis.map((b) => (b === 'QFQ' ? '前复权' : b === 'NONE' ? '价格指数' : b)).join('、') || '暂无样本'}
          </span>
        ))}
      </details>
    </div>
  );
}

type Props = {
  source: Source;
  names: Record<string, string>;
  initial: { key: string; weight: number }[];
  asOf?: string;
  days?: number;
};
export function PortfolioAllocation({ source, names, initial, asOf = today(), days = 180 }: Props) {
  const [assets, setAssets] = useState<Asset[]>(() => initial.map((a) => ({ ...a, budget: 1 })));
  const [date, setDate] = useState(asOf),
    [lookback, setLookback] = useState(days);
  const [method, setMethod] = useState<keyof typeof methods>('MAX_UTILITY');
  const [forecast, setForecast] = useState(defaultForecast);
  const [cash, setCash] = useState(10),
    [cap, setCap] = useState(100),
    [sector, setSector] = useState('');
  const [turn, setTurn] = useState(100),
    [cost, setCost] = useState(0),
    [goal, setGoal] = useState(5),
    [rf, setRf] = useState(0);
  const [result, setResult] = useState<Result>(),
    [error, setError] = useState(''),
    [busy, setBusy] = useState(false);
  const request = useRef<AbortController>();
  useEffect(() => () => request.current?.abort(), []);
  function reset() {
    request.current?.abort();
    setBusy(false);
    setResult(undefined);
    setError('');
  }
  async function submit(e: FormEvent) {
    e.preventDefault();
    reset();
    const ctrl = new AbortController();
    request.current = ctrl;
    setBusy(true);
    try {
      const data = await api<Result>('/api/quant/portfolio-allocation', {
        method: 'POST',
        signal: ctrl.signal,
        body: JSON.stringify({
          source,
          asOf: date,
          days: lookback,
          assets: assets.map((a) => ({ key: a.key, current: a.weight / 100, budget: a.budget })),
          forecast: {
            ...forecast,
            views: forecast.views.map(({ asset, relativeTo, periodReturn, confidence }) => ({
              asset,
              relativeTo,
              periodReturn,
              confidence,
            })),
          },
          policy: {
            method,
            cash: cash / 100,
            cap: cap / 100,
            sectorCap: source === 'STOCK' && sector !== '' ? Number(sector) / 100 : null,
            maxTurnover: turn / 100,
            costBps: cost,
            targetReturn: goal / 100,
            riskFree: rf / 100,
          },
        }),
      });
      if (!ctrl.signal.aborted) {
        setResult(data);
      }
    } catch (e) {
      if (!ctrl.signal.aborted) {
        setError(e instanceof Error ? e.message : '配置计算失败');
      }
    } finally {
      if (!ctrl.signal.aborted) {
        setBusy(false);
      }
    }
  }
  const total = assets.reduce((s, a) => s + a.weight, 0),
    keys = new Set(assets.map((a) => a.key));
  function update(index: number, update: Partial<Asset>) {
    setAssets((list) => list.map((a, i) => (i === index ? { ...a, ...update } : a)));
  }
  return (
    <details
      className="pa-work"
      open={new URLSearchParams(window.location.search).get('allocation') === 'returns' || undefined}
    >
      <summary>
        <span>
          <strong>{source === 'STOCK' ? '多资产组合配置' : '策略资金配置'}</strong>
          <small>预期收益、投资观点与目标仓位</small>
        </span>
      </summary>
      <form onSubmit={submit} onChange={reset}>
        <div className="pa-inputs">
          <section>
            <h4>参考组合</h4>
            <div className="pa-assets">
              {assets.map((a, i) => (
                <div key={a.key}>
                  <span>{names[a.key] ?? '未命名标的'}</span>
                  <label>
                    参考 %{' '}
                    <input
                      type="number"
                      step="any"
                      min="0"
                      max="100"
                      required
                      aria-label={names[a.key] + '参考权重'}
                      value={a.weight}
                      onChange={(e) => update(i, { weight: Number(e.target.value) })}
                    />
                  </label>
                  {method === 'RISK_BUDGET' && (
                    <label>
                      预算份数{' '}
                      <input
                        type="number"
                        min=".001"
                        max="100"
                        step="any"
                        required
                        aria-label={names[a.key] + '风险预算'}
                        value={a.budget}
                        onChange={(e) => update(i, { budget: Number(e.target.value) })}
                      />
                    </label>
                  )}
                  <button
                    type="button"
                    aria-label={'移除' + names[a.key]}
                    onClick={() => {
                      reset();
                      setForecast({
                        ...forecast,
                        views: forecast.views.filter((v) => v.asset !== a.key && v.relativeTo !== a.key),
                      });
                      setAssets(assets.filter((_, j) => j !== i));
                    }}
                  >
                    ×
                  </button>
                </div>
              ))}
            </div>
            <select
              aria-label="加入配置对象"
              value=""
              disabled={assets.length >= 16}
              onChange={(e) => setAssets([...assets, { key: e.target.value, weight: 0, budget: 1 }])}
            >
              <option value="">＋ 加入配置对象</option>
              {Object.entries(names)
                .filter(([k]) => !keys.has(k))
                .map(([k, n]) => (
                  <option key={k} value={k}>
                    {n}
                  </option>
                ))}
            </select>
            <p>
              {total > 100.0000001 ? '参考权重之和超过 100%' : '参考现金 ' + pct(Math.max(0, 1 - total / 100))} ·{' '}
              {assets.length} 项
            </p>
          </section>
          <section>
            <h4>配置条件</h4>
            <div className="pa-fields">
              <label>
                配置目标
                <select value={method} onChange={(e) => setMethod(e.target.value as keyof typeof methods)}>
                  {Object.entries(methods).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                截止日
                <input type="date" value={date} required max={today()} onChange={(e) => setDate(e.target.value)} />
              </label>
              <label>
                观察区间
                <select value={lookback} onChange={(e) => setLookback(+e.target.value)}>
                  {[90, 180, 365, 730, 1095].map((v) => (
                    <option key={v} value={v}>
                      {v} 自然日
                    </option>
                  ))}
                </select>
              </label>
              <label>
                预留现金 %
                <input
                  required
                  type="number"
                  min="0"
                  max="100"
                  step="any"
                  value={cash}
                  onChange={(e) => setCash(+e.target.value)}
                />
              </label>
              <label>
                单项上限 %
                <input
                  required
                  type="number"
                  min=".01"
                  max="100"
                  step="any"
                  value={cap}
                  onChange={(e) => setCap(+e.target.value)}
                />
              </label>
              <label>
                单边换手上限 %
                <input
                  required
                  type="number"
                  min="0"
                  max="100"
                  step="any"
                  value={turn}
                  onChange={(e) => setTurn(+e.target.value)}
                />
              </label>
              {source === 'STOCK' && (
                <label>
                  行业上限 %
                  <input
                    type="number"
                    min=".01"
                    max="100"
                    step="any"
                    placeholder="不限"
                    value={sector}
                    onChange={(e) => setSector(e.target.value)}
                  />
                </label>
              )}
              <label>
                费率（基点）
                <input
                  required
                  type="number"
                  min="0"
                  max="1000"
                  step="any"
                  value={cost}
                  onChange={(e) => setCost(+e.target.value)}
                />
              </label>
              {method === 'TARGET_RETURN' && (
                <label>
                  目标年化收益 %
                  <input
                    required
                    type="number"
                    min="-500"
                    max="1000"
                    step="any"
                    value={goal}
                    onChange={(e) => setGoal(+e.target.value)}
                  />
                </label>
              )}
              <label>
                无风险年利率 %
                <input
                  required
                  type="number"
                  min="0"
                  max="25"
                  step="any"
                  value={rf}
                  onChange={(e) => setRf(+e.target.value)}
                />
              </label>
            </div>
          </section>
        </div>
        <ForecastInputs
          value={forecast}
          update={(v) => {
            reset();
            setForecast(v);
          }}
          assets={assets}
          names={names}
          stock={source === 'STOCK'}
          robust={method === 'ROBUST_UTILITY'}
        />
        <footer>
          <span>
            按历史{source === 'STOCK' ? '收盘价格' : source === 'HISTORY' ? '回测净值' : '模拟净值'}
            估算，仅计算配置。
          </span>
          <button disabled={busy || assets.length < 2 || total > 100.0000001}>
            {busy ? '正在求解…' : '计算目标配置'}
          </button>
        </footer>
      </form>
      {error && (
        <p role="alert" className="pa-notice">
          {error}
        </p>
      )}
      {result && <AllocationReport result={result} names={names} riskBudget={method === 'RISK_BUDGET'} />}
    </details>
  );
}
