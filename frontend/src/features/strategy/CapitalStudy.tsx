import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import './CapitalStudy.css';
import './PortfolioRiskCommand.css';

const endpoint = '/api/quant/capital-studies';
export const methods = { TREND: '指数趋势', VOLATILITY: '波动率目标', BREADTH: '市场宽度' };
type Method = keyof typeof methods;
type Leg = 'DYNAMIC' | 'MATCHED' | 'FIXED';
export const legName: Record<Leg, string> = { DYNAMIC: '动态仓位', MATCHED: '匹配固定仓位', FIXED: '原策略上限' };
const colors: Record<Leg, string> = { DYNAMIC: '#75ddcc', MATCHED: '#d2b0ff', FIXED: '#e4b77d' };
const trends: Record<string, string> = { UP: '上涨', RANGE: '震荡', DOWN: '下跌' };
const published: Record<string, string> = {
  RISK_ON: '风险偏好上升',
  HIGH_LEVEL_DIVERGENCE: '高位分化',
  SELL_OFF: '抛售',
  POST_SELL_OFF_REPAIR: '下跌后修复',
  RANGE_ROTATION: '震荡轮动',
};
const explain: Record<Method, string> = {
  TREND: '沪深 300 近 20 日涨幅超过 2% 时，股票仓位上限为 100%。跌幅超过 2% 时为 35%，其余为 65%。',
  VOLATILITY: '用 15% 的年化波动目标除以沪深 300 近 20 日年化波动率，最高投入 100%。',
  BREADTH: '前一交易日收盘后记录的上涨家数占比达到 60% 时，上限为 100%。不超过 40% 时为 35%，其余为 65%。',
};
const pct = (v: number | null | undefined, digits = 1) => (v == null ? '—' : (100 * v).toFixed(digits) + '%');
const signed = (v: number) => (v > 0 ? '+' : '') + (v * 100).toFixed(2);
const money = (v: number) =>
  '¥ ' + v.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const message = (e: unknown) => (e instanceof Error ? e.message : '读取失败，请重试');
type Market = {
  day: string;
  trend: string;
  vol20: number;
  return20: number;
  breadth: number | null;
  breadthAt: string | null;
  publishedStage?: string;
};
type Daily = {
  day: string;
  marketDay: string | null;
  equity: number;
  target: number;
  actual: number;
  cash: number;
  fees: number;
  dayFees: number;
  fills: number;
  drawdown: number;
  targets: Record<string, number> | null;
  skipped?: string;
  decision: { signal: number | null; ceiling: number; target: number | null } | null;
  blockers: string[];
  executions: { at: string; code: string; side: string; price: number; quantity: number; fee: number }[];
};
type Arm = {
  leg: Leg;
  net: number;
  drawdown: number;
  meanActual: number;
  meanTarget: number;
  fees: number;
  slippage: number;
  fills: number;
  daily: Daily[];
};
type Report = {
  id: number;
  version: number;
  name: string;
  method: Method;
  calibration: { first: string; last: string; days: number; fixed: number; meanTarget: number };
  capital: number;
  first: string;
  last: string;
  market: Market[];
  legs: Arm[];
  names: Record<string, string>;
  accounts: Partial<Record<Leg, number>>;
};
type Catalog = {
  sources: { id: number; name: string; days: number; first: string; last: string; capital: number }[];
  studies: { id: number; version: number; method: Method }[];
};
type Series = { name: string; color: string; values: number[]; dashed?: boolean };

function Trace({
  series,
  index,
  days,
  label,
  select,
}: {
  series: Series[];
  index: number;
  days: string[];
  label: string;
  select: (index: number) => void;
}) {
  const values = series.flatMap((s) => s.values);
  const low = Math.min(0, ...values),
    high = Math.max(0, ...values);
  const span = high - low || 0.01;
  const y = (v: number) => 148 - (132 * (v - low)) / span;
  const x = (i: number) => 56 + (836 * i) / Math.max(1, days.length - 1);
  const ticks = [high, high - span / 3, high - (2 * span) / 3, low];
  const primary = series[0];
  const areaPath =
    primary && days.length >= 2
      ? `M ${x(0)},${y(0)} ` +
        primary.values.map((v, i) => `L ${x(i)},${y(v)}`).join(' ') +
        ` L ${x(days.length - 1)},${y(0)} Z`
      : '';
  return (
    <figure className="cs-trace">
      <figcaption>
        <b>{label}</b>
        <span>
          {series.map((s) => (
            <small key={s.name} style={{ color: s.color }}>
              {s.dashed ? '┄' : '━'} {s.name}
            </small>
          ))}
        </span>
      </figcaption>
      <svg
        viewBox="0 0 904 168"
        role="img"
        aria-label={label + '，' + days[0] + ' 至 ' + days[days.length - 1]}
        onPointerDown={(event) => {
          const svg = event.currentTarget;
          const transform = svg.getScreenCTM();
          if (transform) {
            const p = new DOMPoint(event.clientX, event.clientY).matrixTransform(transform.inverse());
            select(Math.min(days.length - 1, Math.max(0, Math.round(((p.x - 56) / 836) * (days.length - 1)))));
          }
        }}
      >
        {ticks.map((v, idx) => (
          <g key={idx}>
            <line x1="56" x2="892" y1={y(v)} y2={y(v)} className="cs-grid" />
            <text x="0" y={y(v) + 4}>
              {pct(v)}
            </text>
          </g>
        ))}
        {low < 0 && high > 0 && (
          <line x1="56" x2="892" y1={y(0)} y2={y(0)} stroke="rgba(142, 166, 189, 0.42)" strokeDasharray="3 3" />
        )}
        {areaPath && <path d={areaPath} fill="rgba(91, 224, 207, 0.11)" />}
        {series.map((s) => (
          <polyline
            key={s.name}
            fill="none"
            strokeWidth="2.5"
            strokeLinejoin="round"
            strokeLinecap="round"
            stroke={s.color}
            strokeDasharray={s.dashed ? '6 4' : undefined}
            points={s.values.map((v, i) => x(i) + ',' + y(v)).join(' ')}
          />
        ))}
        <line x1={x(index)} x2={x(index)} y1="8" y2="156" className="cs-cursor" />
        {series.map((s) => (
          <circle key={s.name} cx={x(index)} cy={y(s.values[index])} r="4" fill={s.color} stroke="#0d151d" strokeWidth="1.5" />
        ))}
      </svg>
    </figure>
  );
}

function MarketHistory() {
  const [rows, setRows] = useState<Market[]>(),
    [error, setError] = useState(''),
    [retry, setRetry] = useState(0),
    [page, setPage] = useState(0);
  useEffect(() => {
    const ctrl = new AbortController();
    setError('');
    api<Market[]>(endpoint + '/market', { signal: ctrl.signal })
      .then((data) => {
        if (!ctrl.signal.aborted) {
          setRows([...data].reverse());
        }
      })
      .catch((e) => {
        if (!ctrl.signal.aborted) {
          setError(message(e));
        }
      });
    return () => ctrl.abort();
  }, [retry]);
  if (error) {
    return (
      <p role="alert">
        {error} <button onClick={() => setRetry((n) => n + 1)}>重新读取</button>
      </p>
    );
  }
  if (!rows) {
    return <p role="status">正在读取市场状态历史…</p>;
  }
  if (!rows.length) {
    return <p>没有满足连续收盘条件的沪深 300 日线。</p>;
  }
  return (
    <section className="cs-history">
      <p>
        {rows[rows.length - 1].day} 至 {rows[0].day} · 重建 {rows.length} 个收盘状态 ·{' '}
        {rows.filter((r) => r.publishedStage).length} 日有当日发布记录 ·{' '}
        {rows.filter((r) => r.breadth != null).length} 日有可用收盘宽度
      </p>
      <div className="cs-table">
        <table>
          <thead>
            <tr>
              {['收盘日', '重建趋势', '20 日收益', '年化波动', '上涨家数占比', '当日发布的 Market Pulse'].map(
                (s) => (
                  <th key={s}>{s}</th>
                ),
              )}
            </tr>
          </thead>
          <tbody>
            {rows.slice(page * 12, page * 12 + 12).map((r) => (
              <tr key={r.day}>
                <th>{r.day}</th>
                <td>{trends[r.trend]}</td>
                <td>{pct(r.return20)}</td>
                <td>{pct(r.vol20)}</td>
                <td>{pct(r.breadth)}</td>
                <td>{published[r.publishedStage ?? ''] ?? '无当日记录'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="cs-pager">
        <button onClick={() => setPage((n) => n - 1)} disabled={!page}>
          较新
        </button>
        <span>
          {page + 1} / {Math.ceil(rows.length / 12)}
        </span>
        <button onClick={() => setPage((n) => n + 1)} disabled={(page + 1) * 12 >= rows.length}>
          较早
        </button>
      </div>
    </section>
  );
}

function Evidence({
  r,
  onOpen,
  onUpdate,
}: {
  r: Report;
  onOpen: (id: number) => void;
  onUpdate: (r: Report) => void;
}) {
  const [index, pickDay] = useState(r.legs[0].daily.length - 1),
    [leg, pickLeg] = useState<Leg>('DYNAMIC'),
    [chart, pickChart] = useState('收益');
  const [busy, setBusy] = useState(false),
    [error, setError] = useState('');
  const dynamic = r.legs.find((s) => s.leg === 'DYNAMIC')!,
    matched = r.legs.find((s) => s.leg === 'MATCHED')!,
    selected = r.legs.find((s) => s.leg === leg)!;
  const p = selected.daily[index],
    market = r.market.find((m) => m.day === p.marketDay),
    days = selected.daily.map((d) => d.day);
  const [first, last] = [r.calibration.first, r.calibration.last];
  async function deploy() {
    setBusy(true);
    setError('');
    try {
      const accounts = await api<Report['accounts']>(endpoint + '/' + r.id + '/accounts', { method: 'POST' });
      onUpdate({ ...r, accounts });
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="cs-results" aria-label="资金管理验证结果">
      <div className="cs-heading">
        <div>
          <small>
            独立验证 · {r.first} 至 {r.last}
          </small>
          <h3>
            {r.name} <span>/ {methods[r.method]}</span>
          </h3>
        </div>
        <span>
          实验 #{r.id} · 每组 {money(r.capital)}
        </span>
      </div>
      <div className="cs-metrics">
        <div data-sign={Math.sign(dynamic.net)}>
          <span>动态组扣费收益</span>
          <strong data-sign={Math.sign(dynamic.net)}>{signed(dynamic.net)}%</strong>
        </div>
        <div data-sign={Math.sign(dynamic.net - matched.net)}>
          <span>相对匹配固定组</span>
          <strong data-sign={Math.sign(dynamic.net - matched.net)}>
            {signed(dynamic.net - matched.net)} <small>个百分点</small>
          </strong>
        </div>
        <div>
          <span>实际平均仓位差</span>
          <strong>
            {signed(dynamic.meanActual - matched.meanActual)} <small>个百分点</small>
          </strong>
        </div>
        <div className="is-warn">
          <span>动态组最大日末回撤</span>
          <strong>{pct(dynamic.drawdown, 2)}</strong>
        </div>
      </div>
      {/* Hero 3-Arm Podium Showdown Cards */}
      <div className="cs-podium-grid" aria-label="三组仓位方案对决">
        {r.legs.map((a) => {
          const isPrimary = a.leg === 'DYNAMIC';
          const roleBadge = a.leg === 'DYNAMIC' ? '主方案 · 动态择时' : a.leg === 'MATCHED' ? '等仓基准' : '原策略对照';
          return (
            <article
              key={a.leg}
              className={`cs-podium-card${isPrimary ? ' is-primary' : ''}${leg === a.leg ? ' is-selected' : ''}`}
              onClick={() => pickLeg(a.leg)}
            >
              <header>
                <div className="cs-podium-name">
                  <i style={{ background: colors[a.leg] }} />
                  <strong>{legName[a.leg]}</strong>
                </div>
                <span className="cs-podium-role">{roleBadge}</span>
              </header>
              <div className="cs-podium-return" data-sign={Math.sign(a.net)}>
                {a.net > 0 ? '+' : ''}{pct(a.net, 2)}
              </div>
              <div className="cs-podium-bar-wrap">
                <div className="cs-podium-bar-label">
                  <span>实际均仓 {pct(a.meanActual)}</span>
                  <small>目标 {pct(a.meanTarget)}</small>
                </div>
                <div className="cs-podium-bar">
                  <i style={{ width: `${Math.min(100, a.meanActual * 100)}%`, background: colors[a.leg] }} />
                </div>
              </div>
              <div className="cs-podium-stats">
                <span>回撤 <b>{pct(a.drawdown, 2)}</b></span>
                <span>费用 <b>{money(a.fees)}</b></span>
                <span>成交 <b>{a.fills} 笔</b></span>
              </div>
            </article>
          );
        })}
      </div>

      <p className="cs-method">
        {explain[r.method]} 各组受原策略持股上限约束。开发期 {first} 至 {last} 共 {r.calibration.days}{' '}
        日，按日均目标仓位校准出固定上限 {pct(r.calibration.fixed)}。验证期各组从等额现金开始。
      </p>
      <div className="cs-table">
        <table>
          <thead>
            <tr>
              {[
                '方案',
                '扣费收益',
                '平均目标仓位',
                '实际平均仓位',
                '日末最大回撤',
                '费用',
                '滑点成本',
                '成交',
              ].map((s) => (
                <th key={s}>{s}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {r.legs.map((a) => (
              <tr key={a.leg}>
                <th>
                  <i style={{ background: colors[a.leg] }} />
                  {legName[a.leg]}
                </th>
                <td data-sign={Math.sign(a.net)}>{a.net > 0 ? '+' : ''}{pct(a.net, 2)}</td>
                <td>{pct(a.meanTarget)}</td>
                <td>{pct(a.meanActual)}</td>
                <td>{pct(a.drawdown, 2)}</td>
                <td>{money(a.fees)}</td>
                <td>{money(a.slippage)}</td>
                <td>{a.fills} 笔</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="cs-analysis">
        <div className="cs-heading">
          <h4>逐日决策与成交</h4>
          <div className="cs-segment">
            {['收益', '回撤', '费用'].map((v) => (
              <button key={v} aria-pressed={chart === v} onClick={() => pickChart(v)}>
                {v}
              </button>
            ))}
          </div>
        </div>
        <Trace
          label={chart === '收益' ? '扣费后累计收益' : chart === '回撤' ? '日末回撤' : '累计费用 / 初始本金'}
          days={days}
          index={index}
          select={pickDay}
          series={r.legs.map((a) => ({
            name: legName[a.leg],
            color: colors[a.leg],
            values: a.daily.map((d) =>
              chart === '收益' ? d.equity / r.capital - 1 : chart === '回撤' ? -d.drawdown : d.fees / r.capital,
            ),
          }))}
        />
        <Trace
          label={legName[leg] + ' · 股票仓位'}
          days={days}
          index={index}
          select={pickDay}
          series={[
            { name: '目标', color: '#a6adc5', dashed: true, values: selected.daily.map((d) => d.target) },
            { name: '实际', color: colors[leg], values: selected.daily.map((d) => d.actual) },
          ]}
        />
        <div className="cs-scrub">
          <time>{days[0]}</time>
          <input
            type="range"
            aria-label="验证交易日"
            aria-valuetext={p.day}
            min={0}
            max={days.length - 1}
            value={index}
            onChange={(e) => pickDay(Number(e.target.value))}
          />
          <time>{days[days.length - 1]}</time>
        </div>
        <div className="cs-heading">
          <h4>
            {p.day} <span>决策记录</span>
          </h4>
          <select aria-label="查看资金方案" value={leg} onChange={(e) => pickLeg(e.target.value as Leg)}>
            {r.legs.map((a) => (
              <option value={a.leg} key={a.leg}>
                {legName[a.leg]}
              </option>
            ))}
          </select>
        </div>
        <div className="cs-evidence">
          <div>
            <small>前一交易日收盘 · {p.marketDay ?? '缺记录'}</small>
            <b>
              {market ? trends[market.trend] : '—'} <em>指数重建</em>
            </b>
            <span>
              20 日收益 {pct(market?.return20)} · 波动 {pct(market?.vol20)}
            </span>
            <span>
              收盘上涨家数占比 {pct(market?.breadth)} · 当时发布{' '}
              {published[market?.publishedStage ?? ''] ?? '无记录'}
            </span>
          </div>
          <div>
            <small>{p.decision ? '14:45 仓位决策' : '当日仓位'}</small>
            <b>
              {pct(p.target)} <em>目标</em> → {pct(p.actual)} <em>实际</em>
            </b>
            <span>
              {p.skipped ||
                (p.decision
                  ? '择时上限 ' + pct(p.decision.signal) + ' · 原组合上限 ' + pct(p.decision.ceiling)
                  : '沿用前次目标，等待策略调仓')}
            </span>
            <span>收盘现金 {money(p.cash)}</span>
          </div>
          <div>
            <small>当日撮合</small>
            <b>
              {p.fills} 笔 <em>费用 {money(p.dayFees)}</em>
            </b>
            <span>扣费后权益 {money(p.equity)}</span>
            <span>日末回撤 {pct(p.drawdown, 2)}</span>
          </div>
        </div>
        {!!p.targets && (
          <p className="cs-targets">
            目标持仓　
            {Object.entries(p.targets)
              .map(([c, w]) => (r.names[c] || '待补名股票') + ' ' + pct(w))
              .join('　') || '现金'}
          </p>
        )}
        {p.executions.length > 0 && (
          <div className="cs-fills">
            {p.executions.map((fill, i) => (
              <span key={i}>
                <time>{fill.at.slice(11, 16)}</time> {fill.side === 'BUY' ? '买入' : '卖出'}{' '}
                {r.names[fill.code] || '待补名股票'} · {fill.quantity} 股 × {money(fill.price)}
              </span>
            ))}
          </div>
        )}
        {p.blockers.length > 0 && (
          <small className="cs-blockers">盘中执行记录 · {p.blockers.join(' / ')}</small>
        )}
      </div>
      <div className="cs-deploy">
        <div>
          <h4>继续模拟观察</h4>
          <p>动态组和匹配固定组各用一份独立本金，盘中按同一套选股规则继续运行。</p>
        </div>
        {r.accounts.DYNAMIC && r.accounts.MATCHED ? (
          <div>
            {(['DYNAMIC', 'MATCHED'] as const).map((v) => (
              <button key={v} onClick={() => onOpen(r.accounts[v]!)}>
                {legName[v]}账户 ↗
              </button>
            ))}
          </div>
        ) : (
          <button className="cs-primary" disabled={busy} onClick={() => void deploy()}>
            {busy ? '正在开户…' : '启动两组模拟'}
          </button>
        )}
      </div>
      {error && <p role="alert">{error}</p>}
    </section>
  );
}

export function CapitalStudy({ onBack, onAccount }: { onBack: () => void; onAccount: (id: number) => void }) {
  const [catalog, setCatalog] = useState<Catalog>(),
    [source, setSource] = useState(0),
    [method, setMethod] = useState<Method>('TREND');
  const [report, setReport] = useState<Report>(),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(''),
    [retry, refresh] = useState(0),
    [market, showMarket] = useState(false);
  useEffect(() => {
    const ctrl = new AbortController();
    setError('');
    api<Catalog>(endpoint, { signal: ctrl.signal })
      .then((c) => {
        if (!ctrl.signal.aborted) {
          setCatalog(c);
          setSource(c.studies[0]?.version ?? c.sources[0]?.id ?? 0);
          setMethod(c.studies[0]?.method ?? 'TREND');
        }
      })
      .catch((e) => {
        if (!ctrl.signal.aborted) {
          setError(message(e));
        }
      });
    return () => ctrl.abort();
  }, [retry]);
  const saved = catalog?.studies.find((s) => s.version === source && s.method === method)?.id;
  useEffect(() => {
    const ctrl = new AbortController();
    if (saved) {
      api<Report>(endpoint + '/' + saved, { signal: ctrl.signal })
        .then((r) => {
          if (!ctrl.signal.aborted) {
            setReport(r);
          }
        })
        .catch((e) => {
          if (!ctrl.signal.aborted) {
            setError(message(e));
          }
        });
    }
    return () => ctrl.abort();
  }, [saved, retry]);
  async function run() {
    setBusy(true);
    setError('');
    try {
      const r = await api<Report>(endpoint + '/source/' + source + '?method=' + method, { method: 'POST' });
      setReport(r);
      setCatalog(
        (c) =>
          c && {
            ...c,
            studies: [
              { id: r.id, version: r.version, method: r.method },
              ...c.studies.filter((s) => s.id !== r.id),
            ],
          },
      );
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  const visible = report?.version === source && report.method === method ? report : undefined;
  return (
    <section className="cs-work" aria-label="择时与资金管理">
      <div className="cs-heading">
        <div className="pr-heading-left">
          <div className="pr-heading-row">
            <span className="pr-kicker">CAPITAL TIMING</span>
            <h2>择时与资金管理</h2>
          </div>
          <p className="pr-heading-sub">沿用每次选股名单与相对权重，对比动态仓位、匹配固定仓位与原策略上限的扣费收益与回撤。</p>
        </div>
        <div className="cs-head-actions">
          <div className="cs-nav">
            {['仓位对照实验', '历史市场状态'].map((s, i) => (
              <button key={s} aria-pressed={market === Boolean(i)} onClick={() => showMarket(Boolean(i))}>
                {s}
              </button>
            ))}
          </div>
          <button type="button" className="cs-back" onClick={onBack}>返回研究总览</button>
        </div>
      </div>
      {market ? (
        <MarketHistory />
      ) : (
        <>
          <div className="cs-controls">
            <label>
              冻结策略
              <select
                disabled={busy}
                value={source}
                onChange={(e) => {
                  setError('');
                  setSource(Number(e.target.value));
                }}
              >
                {!source && <option value="0">暂无可用策略</option>}
                {catalog?.sources.map((s) => (
                  <option key={s.id} value={s.id}>
                    #{s.id} {s.name} · {s.days} 日
                  </option>
                ))}
              </select>
            </label>
            <label>
              择时方法
              <select
                disabled={busy}
                value={method}
                onChange={(e) => {
                  setError('');
                  setMethod(e.target.value as Method);
                }}
              >
                {Object.entries(methods).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
            <button className="cs-primary" disabled={busy || !source} onClick={() => void run()}>
              {busy ? '正在逐笔撮合…' : '运行三组对照'}
            </button>
          </div>
          {error && (
            <div className="pr-alert-card" role="alert">
              <div className="pr-alert-copy">
                <strong>仓位实验读取失败</strong>
                <small>{error}</small>
              </div>
              <button type="button" onClick={() => refresh((n) => n + 1)}>重新读取</button>
            </div>
          )}
          {visible ? (
            <Evidence key={visible.id} r={visible} onOpen={onAccount} onUpdate={setReport} />
          ) : (
            <p className="pr-loading-card" role="status">
              {!catalog || saved
                ? '正在读取实验…'
                : source
                  ? '选择择时方法后运行，即可比较三份独立账本。'
                  : '需要先完成一项保留逐期选股和行情快照的经典策略回测。'}
            </p>
          )}
        </>
      )}
    </section>
  );
}
