import { useState } from 'react';
import { KPIs, Panel } from './DeskStudy';
import { fmt, pct, styleFactors, yuan } from './portfolioPlanTypes';
import { allocationMethods, cycles, type CapitalPolicy } from './CapitalPolicy';
import './CapitalManagement.css';

type Amounts = Record<string, number>;
type Sleeve = {
  equity: number;
  invested: number;
  cash: number;
  receivable: number;
  nav: number;
  units: number;
  netFlows: number;
  profit: number;
  fees: number;
  realized: number;
  unrealized: number;
};
type Event =
  | { kind: 'TRANSFER'; at: string; source: string; target: string; amount: number }
  | { kind: 'CROSS'; at: string; strategy: string; code: string; quantity: number; amount: number };
type Decision = {
  method: CapitalPolicy['method'];
  cycle: CapitalPolicy['cycle'];
  samples: number;
  keys: string[];
  correlation: (number | null)[][] | null;
  capacities: Amounts;
  vol: number | null;
  risk: number[] | null;
  stockRisk?: number[] | null;
  stockVol?: number | null;
  targetRiskBudget?: number[];
  reason: string;
  updated: boolean;
};
export type CapitalLedger = {
  start: string | null;
  weights: Amounts;
  rows: Record<string, Sleeve>;
  events: Event[];
  decision?: Decision | null;
};
type Performance = {
  capital: Amounts;
  strategies: Amounts;
  style: Amounts;
  industry: Record<string, { allocation: number; selection: number; interaction: number }>;
  days: number;
  industryDays: number;
  styleDays: number;
  net: number;
  industryBenchmark: number;
  industryResidual: number;
  industryUncovered: number;
  reconcile: number;
};
export type CapitalPoint = {
  day: string;
  equity: number;
  capitalLedger?: CapitalLedger | null;
  performance?: Performance | null;
};
export type CapitalRun = { curve: CapitalPoint[]; snapshot: { capitalLedger?: CapitalLedger | null } };
const colors = ['#59c5d5', '#8299ef', '#d5aa71', '#ac86cf', '#72b791', '#e39186', '#8ab4d0', '#9aab7a'];
const swatch = (key: string, i: number) => (key === 'reserve' ? '#637381' : colors[i % colors.length]);
const capitalNames: Record<string, string> = {
  strategy: '初始权重估算毛收益',
  allocation: '资本权重偏离贡献',
  execution: '成交价差',
  fees: '交易费用',
};
const styles: Record<string, string> = {
  ...styleFactors,
  specificAndTrading: '特有收益与交易影响',
  uncovered: '模型未覆盖期间',
};
function periodPerformance(end: Performance, before?: Performance | null): Performance {
  if (!before) {
    return end;
  }
  const amounts = (a: Amounts, b: Amounts) =>
    Object.fromEntries(Object.entries(a).map(([k, v]) => [k, v - (b[k] ?? 0)]));
  const industry = Object.fromEntries(
    Object.entries(end.industry).map(([k, v]) => {
      const prev = before.industry[k];
      return [
        k,
        {
          allocation: v.allocation - (prev?.allocation ?? 0),
          selection: v.selection - (prev?.selection ?? 0),
          interaction: v.interaction - (prev?.interaction ?? 0),
        },
      ];
    }),
  );
  return {
    capital: amounts(end.capital, before.capital),
    strategies: amounts(end.strategies, before.strategies),
    style: amounts(end.style, before.style),
    industry,
    days: end.days - before.days,
    industryDays: end.industryDays - before.industryDays,
    styleDays: end.styleDays - before.styleDays,
    net: end.net - before.net,
    industryBenchmark: end.industryBenchmark - before.industryBenchmark,
    industryResidual: end.industryResidual - before.industryResidual,
    industryUncovered: end.industryUncovered - before.industryUncovered,
    reconcile: end.reconcile - before.reconcile,
  };
}
function Stack({
  points,
  keys,
  name,
}: {
  points: CapitalPoint[];
  keys: string[];
  name: (k: string) => string;
}) {
  const data = points.filter((p) => p.capitalLedger && p.equity > 0);
  if (!data.length) {
    return <p className="ds-note">首个收盘后显示各策略的实际资本占比。</p>;
  }
  const columns = data.map((p) => {
    let level = 0;
    return keys.map((k) => {
      const start = level;
      level += (p.capitalLedger?.rows[k]?.equity ?? 0) / p.equity;
      return [start, level];
    });
  });
  const y = (w: number) => 103 - 100 * w;
  const x = (i: number) => (data.length > 1 ? 40 + (565 * i) / (data.length - 1) : 40);
  return (
    <>
      <svg
        className="cm-stack"
        viewBox="0 0 640 133"
        role="img"
        aria-label="各策略及预留现金占总权益的历史比例"
      >
        {[0, 0.5, 1].map((w) => (
          <g key={w}>
            <line x1="40" x2="605" y1={y(w)} y2={y(w)} />
            <text x="34" y={y(w) + 4} textAnchor="end">
              {w * 100}%
            </text>
          </g>
        ))}
        {keys.map((k, j) => {
          const top = columns.map((c, i) => [x(i), y(c[j][1])]);
          const bottom = columns.map((c, i) => [x(i), y(c[j][0])]).reverse();
          return data.length === 1 ? (
            <rect
              key={k}
              x="40"
              width="8"
              y={top[0][1]}
              height={Math.max(0, bottom[0][1] - top[0][1])}
              fill={swatch(k, j)}
            />
          ) : (
            <polygon key={k} points={[...top, ...bottom].map((p) => p.join(',')).join(' ')} fill={swatch(k, j)}>
              <title>{name(k)}</title>
            </polygon>
          );
        })}
        <text x="40" y="125">
          {data[0].day}
        </text>
        {data.length > 1 && (
          <text x="605" y="125" textAnchor="end">
            {data[data.length - 1]?.day}
          </text>
        )}
      </svg>
      <div className="cm-legend">
        {keys.map((k, i) => (
          <span key={k}>
            <i style={{ background: swatch(k, i) }} />
            {name(k)}
          </span>
        ))}
      </div>
    </>
  );
}
function RiskShare({ value }: { value?: number | null }) {
  return (
    <div className="cm-risk-share">
      {pct(value ?? null)}
      {value != null && (
        <i>
          <b style={{ width: Math.min(100, Math.abs(value) * 100) + '%' }} />
        </i>
      )}
    </div>
  );
}
function Contributions({ data, labels }: { data: Amounts; labels: Record<string, string> }) {
  const scale = Math.max(1, ...Object.values(data).map(Math.abs));
  return (
    <div className="cm-values">
      {Object.entries(data).map(([k, v]) => (
        <div key={k}>
          <span>{labels[k] ?? k}</span>
          <i>
            <b
              style={{ width: (Math.abs(v) / scale) * 100 + '%', background: v < 0 ? '#67bca5' : '#e4a095' }}
            />
          </i>
          <strong>{yuan(v)}</strong>
        </div>
      ))}
    </div>
  );
}

export function CapitalManagement({
  run,
  member,
  names,
  windowDays,
  preview = false,
}: {
  run: CapitalRun;
  member: (id: number) => string;
  names: Record<string, string>;
  windowDays?: number;
  preview?: boolean;
}) {
  const [date, setDate] = useState(''),
    [since, setSince] = useState('');
  const eligible = run.curve.filter((v) => v.capitalLedger);
  const selected = eligible.find((p) => p.day === date);
  const point = selected ?? eligible[eligible.length - 1];
  const ledger = selected?.capitalLedger ?? run.snapshot.capitalLedger ?? point?.capitalLedger;
  if (!ledger) {
    return (
      <p className="ds-note">
        尚无策略子账本。新模拟账户在首个行情时段开始记账，旧版历史回测可从冻结行情补算。
      </p>
    );
  }
  const name = (id: string) => (id === 'reserve' ? '预留现金' : member(Number(id)) + ' · #' + id);
  const ids = Object.keys(ledger.rows),
    equity = Object.values(ledger.rows).reduce((s, r) => s + r.equity, 0);
  const invested = Object.values(ledger.rows).reduce((s, r) => s + r.invested, 0);
  const decision = ledger.decision;
  const attributionDates = eligible.filter((p) => p.performance && point && p.day < point.day);
  const base = attributionDates.find((p) => p.day === since);
  const perf = point?.performance ? periodPerformance(point.performance, base?.performance) : null;
  const past = eligible.filter((p) => !selected || p.day <= selected.day);
  const events = past.flatMap((p) => p.capitalLedger?.events ?? []);
  if (!selected) {
    events.push(...ledger.events.filter((e) => !point || e.at.slice(0, 10) > point.day));
  }
  return (
    <div className="cm-report">
      <div className="cm-heading">
        <h3>{preview ? '冻结信号回放 · 固定预算' : '策略资本分布'}</h3>
        <label>
          账本时点{' '}
          <select value={selected?.day ?? ''} onChange={(e) => setDate(e.target.value)}>
            <option value="">最新账本</option>
            {eligible
              .slice()
              .reverse()
              .map((p) => (
                <option key={p.day}>{p.day}</option>
              ))}
          </select>
        </label>
      </div>
      <KPIs
        items={[
          ['总资本', yuan(equity)],
          ['股票敞口', pct(equity ? invested / equity : null)],
          ['成员策略', String(ids.filter((k) => k !== 'reserve').length)],
          ['策略净值年化波动', pct(decision?.vol ?? null)],
          ['持仓穿透年化波动', pct(decision?.stockVol ?? null)],
        ]}
      />
      <div className="cm-pair">
        <Panel title="历史资本配置" aside={<small>{past.length} 个收盘日 · 实际权益占比</small>}>
          <Stack points={past} keys={ids} name={name} />
        </Panel>
        <Panel
          title="策略净值相关性"
          aside={
            <small>
              {decision?.samples ?? 0}
              {windowDays ? ' / ' + windowDays : ''} 个共同收益日
            </small>
          }
        >
          {decision?.correlation ? (
            <div className="cm-scroll">
              <table className="cm-matrix">
                <thead>
                  <tr>
                    <th>策略版本</th>
                    {decision.keys.map((k) => (
                      <th key={k} title={name(k)}>
                        #{k}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {decision.keys.map((k, i) => (
                    <tr key={k}>
                      <th title={name(k)}>#{k}</th>
                      {decision.correlation?.[i].map((v, j) => (
                        <td
                          key={j}
                          title={name(k) + ' × ' + name(decision.keys[j])}
                          style={{
                            background:
                              v == null
                                ? 'transparent'
                                : v < 0
                                  ? 'rgba(192,126,117,' + Math.abs(v) * 0.55 + ')'
                                  : 'rgba(68,148,175,' + Math.abs(v) * 0.65 + ')',
                          }}
                        >
                          {fmt(v)}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="ds-note">
              {decision ? '完整净值窗口形成后显示策略相关性。' : '启用策略资本政策后，按共同收盘日估计相关性。'}
            </p>
          )}
        </Panel>
      </div>
      <Panel title="策略子账本" aside={<small>人民币 · 初始资金和后续调拨均按份额入账</small>}>
        <div className="cm-scroll">
          <table>
            <thead>
              <tr>
                {[
                  '策略',
                  '目标预算',
                  '实际权益',
                  '待调拨¹',
                  '单位净值',
                  '现金 / 应收',
                  '持仓市值',
                  '累计盈亏',
                  '已实现 / 未实现',
                  '累计费用',
                  '容量上限',
                ].map((k) => (
                  <th key={k}>{k}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {ids.map((k, i) => {
                const r = ledger.rows[k],
                  gap = equity * (ledger.weights[k] ?? 0) - r.equity;
                return (
                  <tr key={k}>
                    <th>
                      <i className="cm-dot" style={{ background: swatch(k, i) }} />
                      {name(k)}
                    </th>
                    <td>{pct(ledger.weights[k] ?? 0)}</td>
                    <td>{fmt(r.equity)}</td>
                    <td>
                      {gap > 0.01 ? '调入 ' : gap < -0.01 ? '调出 ' : ''}
                      {fmt(Math.abs(gap))}
                    </td>
                    <td>{fmt(r.nav, 4)}</td>
                    <td>
                      {fmt(r.cash)} / {fmt(r.receivable)}
                    </td>
                    <td>{fmt(r.invested)}</td>
                    <td>{fmt(r.profit)}</td>
                    <td>
                      {fmt(r.realized)} / {fmt(r.unrealized)}
                    </td>
                    <td>{fmt(r.fees)}</td>
                    <td>{fmt(decision?.capacities[k] ?? null)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <p className="ds-note">¹ 目标资本与实际权益之差。资金调拨使用可用现金，市场涨跌也会使权益偏离预算。</p>
      </Panel>
      <div className="cm-pair">
        <Panel title="策略风险贡献" aside={<small>按组合方差分解</small>}>
          <table>
            <thead>
              <tr>
                <th>策略</th>
                <th>资本权重</th>
                <th>净值贡献</th>
                <th>持仓穿透</th>
                <th>目标风险配比</th>
              </tr>
            </thead>
            <tbody>
              {(decision?.keys ?? ids.filter((k) => k !== 'reserve')).map((k, i) => (
                <tr key={k}>
                  <th>{name(k)}</th>
                  <td>{pct(equity ? ledger.rows[k].equity / equity : null)}</td>
                  <td>
                    <RiskShare value={decision?.risk?.[i]} />
                  </td>
                  <td>
                    <RiskShare value={decision?.stockRisk?.[i]} />
                  </td>
                  <td>{pct(decision?.targetRiskBudget?.[i] ?? null)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {decision && (
            <p className="ds-note">
              {allocationMethods[decision.method]} · {cycles[decision.cycle]} · {decision.reason}
            </p>
          )}
        </Panel>
        <Panel
          title={base ? '区间盈亏归因' : '累计盈亏归因'}
          aside={
            <label>
              <select
                aria-label="归因起算时点"
                value={base?.day ?? ''}
                onChange={(e) => setSince(e.target.value)}
              >
                <option value="">自建账起</option>
                {attributionDates.map((p) => (
                  <option key={p.day} value={p.day}>
                    {p.day} 收盘后
                  </option>
                ))}
              </select>{' '}
              至 {point?.day ?? '首个收盘'}
            </label>
          }
        >
          {perf ? (
            <>
              <p className="ds-note">按每日期初权益、初始权重与成员毛净值涨跌估算基础收益。实际毛收益与估算值之差含权重漂移。衡量调拨增益需独立运行两套预算政策。</p>
              <Contributions data={perf.capital} labels={capitalNames} />
              <p className="cm-total">
                {base ? '区间盈亏' : '累计盈亏'} <b>{yuan(perf.net)}</b>
                <small>分项核对差额 {fmt(perf.reconcile)}</small>
              </p>
            </>
          ) : (
            <p className="ds-note">等待首份收盘归因。</p>
          )}
        </Panel>
      </div>
      {perf && (
        <details className="cm-details">
          <summary>行业、风格与各策略的收益贡献</summary>
          <div className="cm-pair">
            <Panel
              title="行业配置与选股"
              aside={
                <small>
                  可分解 {perf.industryDays} / {Math.max(0, perf.days - (base ? 0 : 1))} 个区间
                </small>
              }
            >
              <div className="cm-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>行业</th>
                      <th>配置</th>
                      <th>选股</th>
                      <th>交互</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(perf.industry).map(([k, r]) => (
                      <tr key={k}>
                        <th>{k}</th>
                        <td>{fmt(r.allocation)}</td>
                        <td>{fmt(r.selection)}</td>
                        <td>{fmt(r.interaction)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="ds-note">
                基准 {yuan(perf.industryBenchmark)} · 实现差额 {yuan(perf.industryResidual)} · 未覆盖{' '}
                {yuan(perf.industryUncovered)}
              </p>
            </Panel>
            <Panel title="风格收益贡献" aside={<small>可分解 {perf.styleDays} 个区间</small>}>
              <Contributions data={perf.style} labels={styles} />
            </Panel>
          </div>
          <Panel title="各成员的实际盈亏">
            <Contributions data={perf.strategies} labels={Object.fromEntries(ids.map((k) => [k, name(k)]))} />
          </Panel>
        </details>
      )}
      <details className="cm-details">
        <summary>策略份额与净投入</summary>
        <table>
          <thead>
            <tr>
              <th>成员</th>
              <th>份额</th>
              <th>单位净值</th>
              <th>累计净投入（元）</th>
              <th>实际权益（元）</th>
            </tr>
          </thead>
          <tbody>
            {ids.map((k) => (
              <tr key={k}>
                <th>{name(k)}</th>
                <td>{fmt(ledger.rows[k].units, 4)}</td>
                <td>{fmt(ledger.rows[k].nav, 4)}</td>
                <td>{fmt(ledger.rows[k].netFlows)}</td>
                <td>{fmt(ledger.rows[k].equity)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
      <details className="cm-details">
        <summary>
          资本调拨与内部持仓转移 <small>{events.length} 条</small>
        </summary>
        {events.length ? (
          <div className="cm-scroll cm-events">
            <table>
              <thead>
                <tr>
                  <th>时间</th>
                  <th>类型</th>
                  <th>策略 / 方向</th>
                  <th>金额（元）</th>
                </tr>
              </thead>
              <tbody>
                {events
                  .slice()
                  .reverse()
                  .map((v, i) => (
                    <tr key={i}>
                      <th>{v.at.slice(0, 16).replace('T', ' ')}</th>
                      <td>{v.kind === 'TRANSFER' ? '现金调拨' : '同股转移'}</td>
                      <td>
                        {v.kind === 'TRANSFER'
                          ? name(v.source) + ' → ' + name(v.target)
                          : name(v.strategy) +
                            ' · ' +
                            (names[v.code] ?? '名称待补') +
                            ' ' +
                            (v.quantity > 0 ? '转入 ' : '转出 ') +
                            Math.abs(v.quantity) +
                            ' 股'}
                      </td>
                      <td>{fmt(v.amount)}</td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="ds-note">截至所选时点没有调拨记录。</p>
        )}
      </details>
    </div>
  );
}
