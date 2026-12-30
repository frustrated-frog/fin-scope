import { FactorRiskPanel, type FactorModel } from './FactorRiskPanel';
import { useEffect, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import { api } from '../../shared/api/client';
import './StrategyBasket.css';
import './PortfolioRiskCommand.css';
import { PortfolioAllocation } from './PortfolioAllocation';

const endpoint = '/api/quant/strategy-baskets';
type Mode = 'HISTORY' | 'FORWARD';
type Allocation = { version: number; bps: number };
type Definition = { mode: Mode; sleeves: Allocation[] };
type Source = {
  id: number;
  name: string;
  family: string | null;
  account: string | null;
  historyDays: number;
  forwardDays: number;
};
type Saved = Definition & { id: number };
type Catalog = { sources: Source[]; saved: Saved[] };
type Row = { day: string; nav: number; legs: number[]; benchmark: number | null };
type Sleeve = {
  version: number;
  name: string;
  initial: number;
  final?: number;
  contribution?: number;
  feeRate?: number | null;
  observed: number;
  first: string | null;
  last: string | null;
  missing: string[];
  missedBars?: number;
};
type Period = { start: string; end: string; change: number; contributions: number[] };
type Exposure = {
  day: string;
  cash: number | null;
  receivable: number | null;
  missing: number[];
  holdings: {
    code: string;
    name: string | null;
    weight: number;
    parts: Record<string, number>;
    stale: boolean;
  }[];
  industries: { industry: string | null; weight: number }[];
};
type Report = {
  factorModel?: FactorModel;
  mode: Mode;
  common: number;
  sleeves: Sleeve[];
  curve: Row[];
  drawdown?: Period;
  week?: Period;
  dailySamples?: number;
  pairs?: { left: number; right: number; rho: number | null; bothDown: number }[];
  exposure?: Exposure;
};
type Window = 'week' | 'drawdown';
const modeName = { HISTORY: '历史回测', FORWARD: '持续模拟' };
const palette = ['#91b7ff', '#efb48a', '#cda4f2', '#f0d67f'];
const pct = (n?: number | null, signed = false) =>
  n == null ? '—' : (signed && n > 0 ? '+' : '') + (100 * n).toFixed(2) + '%';
const pp = (n?: number) => (n == null ? '—' : (n > 0 ? '+' : '') + (100 * n).toFixed(2) + ' 个百分点');
const errorText = (e: unknown) => (e instanceof Error ? e.message : '读取失败，请重试');
function post<T>(path: string, data: unknown, signal?: AbortSignal) {
  return api<T>(endpoint + path, { method: 'POST', body: JSON.stringify(data), signal });
}
function equal(ids: number[]): Allocation[] {
  return ids.map((version, i) => ({
    version,
    bps: Math.floor(10000 / ids.length) + Number(i < 10000 % ids.length),
  }));
}
function defaults(mode: Mode, sources: Source[]): Definition {
  const available = sources.filter((s) => (mode === 'HISTORY' ? s.historyDays >= 2 : s.account));
  const families =
    mode === 'HISTORY' ? ['TREND', 'REVERSION'].map((f) => available.find((s) => s.family === f)) : [];
  const ids =
    families.length && families.every(Boolean)
      ? families.map((s) => s!.id)
      : [...available]
          .sort((a, b) => (mode === 'FORWARD' ? b.forwardDays - a.forwardDays : b.historyDays - a.historyDays))
          .slice(0, 2)
          .map((s) => s.id);
  return { mode, sleeves: equal(ids) };
}

function Curves({
  report,
  index,
  pick,
  window,
}: {
  report: Report;
  index: number;
  window: Window;
  pick: (i: number) => void;
}) {
  const { curve, sleeves } = report;
  const keys = ['组合', ...sleeves.map((s) => '#' + s.version + ' ' + s.name), '沪深 300'];
  const colors = ['#64e0cf', ...sleeves.map((_, i) => palette[i]), '#8892a8'];
  const read = (p: Row, k: number) => (k === 0 ? p.nav : k > sleeves.length ? p.benchmark : p.legs[k - 1]);
  const values = curve.flatMap((p) => [1, p.nav, ...p.legs, ...(p.benchmark == null ? [] : [p.benchmark])]);
  const min = Math.min(...values),
    max = Math.max(...values),
    pad = Math.max((max - min) * 0.12, 0.001);
  const low = min - pad,
    high = max + pad;
  const x = (i: number) => 70 + (720 * i) / Math.max(1, curve.length - 1);
  const y = (v: number) => 16 + (162 * (high - v)) / (high - low);
  const active = curve[index];
  const period = report[window];
  const band =
    period && period.start !== period.end
      ? [x(curve.findIndex((p) => p.day === period.start)), x(curve.findIndex((p) => p.day === period.end))]
      : null;
  return (
    <section className="sb-plot">
      <header>
        <h3>净值轨迹</h3>
        <time>{active.day}</time>
      </header>
      <div className="sb-legend">
        {band && <span className="sb-band-key">{window === 'week' ? '最差连续五日' : '最大回撤区间'}</span>}
        {keys.map((label, k) => (
          <span key={label}>
            <i style={{ background: colors[k] }} />
            {label} <b>{read(active, k)?.toFixed(4) ?? '—'}</b>
          </span>
        ))}
      </div>
      <svg
        viewBox="0 0 806 208"
        role="img"
        aria-label="组合、各策略与沪深300的收盘净值"
        onPointerMove={(e) => {
          const transform = e.currentTarget.getScreenCTM();
          if (!transform) {
            return;
          }
          const local = new DOMPoint(e.clientX, e.clientY).matrixTransform(transform.inverse());
          const pos = (local.x - 70) / 720;
          pick(Math.min(curve.length - 1, Math.max(0, Math.round(pos * (curve.length - 1)))));
        }}
      >
        {band && <rect x={band[0]} y={16} width={band[1] - band[0]} height={162} className="sb-band" />}
        {[0, 1, 2, 3, 4].map((t) => {
          const v = high - ((high - low) * t) / 4;
          return (
            <g key={t}>
              <line x1="70" x2="790" y1={y(v)} y2={y(v)} className="sb-grid" />
              <text x="58" y={y(v) + 4} textAnchor="end">
                {v.toFixed(3)}
              </text>
            </g>
          );
        })}
        {keys.map((_, k) => {
          let previous = false;
          const path = curve
            .map((p, i) => {
              const val = read(p, k);
              if (val == null) {
                previous = false;
                return '';
              }
              const cmd = previous ? 'L' : 'M';
              previous = true;
              return cmd + x(i) + ' ' + y(val);
            })
            .join(' ');
          return (
            <path
              key={k}
              d={path}
              fill="none"
              stroke={colors[k]}
              strokeWidth={k === 0 ? 3 : 1.6}
              strokeDasharray={k === keys.length - 1 ? '5 5' : undefined}
            />
          );
        })}
        <line x1={x(index)} x2={x(index)} y1="16" y2="178" className="sb-guide" />
        <circle cx={x(index)} cy={y(active.nav)} r="4.5" fill={colors[0]} />
        <text x="70" y="201">
          {curve[0].day}
        </text>
        <text x="790" y="201" textAnchor="end">
          {curve[curve.length - 1].day}
        </text>
      </svg>
      <input
        aria-label="查看收盘日净值"
        type="range"
        min={0}
        max={curve.length - 1}
        value={index}
        onChange={(e) => pick(+e.target.value)}
      />
    </section>
  );
}

function Positions({ value }: { value: Exposure }) {
  return (
    <section className="sb-panel sb-positions">
      <header>
        <h3>穿透持仓</h3>
        <time>{value.day} 收盘</time>
      </header>
      {value.missing.length ? (
        <p role="status">
          策略 {value.missing.map((id) => '#' + id).join('、')} 的持仓无法与当日净资产核对，该日组合明细暂缺。
        </p>
      ) : (
        <>
          <div className="sb-cash">
            <span>
              现金 <b>{pct(value.cash)}</b>
            </span>
            <span>
              共同持股 <b>{value.holdings.filter((h) => Object.keys(h.parts).length > 1).length} 只</b>
            </span>
            {!!value.receivable && <span>应收权益 {pct(value.receivable)}</span>}
          </div>
          {value.holdings.length ? (
            <table>
              <thead>
                <tr>
                  <th>股票</th>
                  <th>来自策略</th>
                  <th>占组合</th>
                </tr>
              </thead>
              <tbody>
                {value.holdings.map((h) => (
                  <tr key={h.code}>
                    <td>
                      {h.name || '名称待补'} {h.stale && <small>沿用估值</small>}
                    </td>
                    <td>
                      {Object.entries(h.parts).map(([id, w]) => (
                        <span key={id} className="sb-part">
                          #{id} · {pct(w)}
                        </span>
                      ))}
                    </td>
                    <td>{pct(h.weight)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p>该日组合没有股票持仓。</p>
          )}
          {value.industries.length > 0 && (
            <div className="sb-industries">
              <h4>行业暴露</h4>
              {value.industries.map((v) => (
                <div key={v.industry ?? 'unknown'}>
                  <span>{v.industry ?? '当时行业未知'}</span>
                  <i>
                    <b style={{ width: pct(v.weight) }} />
                  </i>
                  <strong>{pct(v.weight)}</strong>
                </div>
              ))}
            </div>
          )}
        </>
      )}
    </section>
  );
}

function Attribution({
  report,
  definition,
  inspect,
  window,
  setWindow,
}: {
  window: Window;
  setWindow: (w: Window) => void;
  report: Report;
  definition: Definition;
  inspect: (day: string) => void;
}) {
  const [lesson, setLesson] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const period = report[window];
  async function explain() {
    setBusy(true);
    setError('');
    try {
      const result = await post<{ text: string; model: string }>('/lesson?window=' + window, definition);
      setLesson(result.text);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="sb-panel sb-attribution">
      <header>
        <h3>亏损来自哪里</h3>
        <select
          aria-label="归因区间"
          value={window}
          disabled={busy}
          onChange={(e) => {
            setWindow(e.target.value as Window);
            setLesson('');
            setError('');
          }}
        >
          <option value="week">最差连续五日</option>
          <option value="drawdown">最大收盘回撤</option>
        </select>
      </header>
      {period && report.common >= 2 ? (
        <>
          <div className="sb-period">
            <b>{pct(period.change, true)}</b>
            <span>
              {period.start} → {period.end}
            </span>
          </div>
          {report.sleeves.map((s, i) => (
            <div className="sb-impact" key={s.version}>
              <span>
                #{s.version} {s.name}
              </span>
              <b>{pp(period.contributions[i])}</b>
            </div>
          ))}
          <p>各项贡献加总为这段区间的组合收益。</p>
          <div className="sb-actions">
            <button onClick={() => inspect(period.start)}>看期初持仓</button>
            <button onClick={() => inspect(period.end)}>看期末持仓</button>
            <button className="sb-accent" disabled={busy} onClick={explain}>
              {busy ? '正在解读…' : 'AI 解读此段'}
            </button>
          </div>
          {lesson && (
            <div className="sb-lesson">
              <strong>AI 账本讲解</strong>
              <ReactMarkdown allowedElements={['p', 'strong', 'em', 'ol', 'ul', 'li', 'code']} unwrapDisallowed>
                {lesson}
              </ReactMarkdown>
            </div>
          )}
          {error && <p role="alert">{error}</p>}
        </>
      ) : (
        <p>该区间的连续收盘样本不足。五日归因需要六个连续交易日的收盘估值。</p>
      )}
    </section>
  );
}

function Results({ report, definition }: { report: Report; definition: Definition }) {
  const [window, setWindow] = useState<Window>(report.week ? 'week' : 'drawdown');
  const [index, setIndex] = useState(report.curve.length - 1);
  const [exposure, setExposure] = useState(report.exposure);
  const [day, setDay] = useState(report.exposure?.day);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    if (!day || day === report.exposure?.day) {
      setExposure(report.exposure);
      setPending(false);
      setError('');
      return;
    }
    const ctrl = new AbortController();
    setPending(true);
    setError('');
    post<Report>('/observe', { ...definition, day }, ctrl.signal)
      .then((r) => {
        if (!ctrl.signal.aborted) {
          setExposure(r.exposure);
        }
      })
      .catch((e) => {
        if (!ctrl.signal.aborted) {
          setError(errorText(e));
        }
      })
      .finally(() => {
        if (!ctrl.signal.aborted) {
          setPending(false);
        }
      });
    return () => ctrl.abort();
  }, [day, report, definition]);
  const last = report.curve[report.curve.length - 1];
  const inspect = (d: string) => {
    setIndex(report.curve.findIndex((p) => p.day === d));
    setDay(d);
  };
  return (
    <>
      {last && (
        <>
          <div className="sb-performance">
            <div data-sign={Math.sign(last.nav - 1)}>
              <small>组合扣费收益</small>
              <strong data-sign={Math.sign(last.nav - 1)}>{pct(last.nav - 1, true)}</strong>
            </div>
            <div data-sign={last.benchmark == null ? 0 : Math.sign(last.benchmark - 1)}>
              <small>沪深 300 同期</small>
              <b data-sign={last.benchmark == null ? 0 : Math.sign(last.benchmark - 1)}>
                {last.benchmark == null ? '—' : pct(last.benchmark - 1, true)}
              </b>
            </div>
            <div className="is-warn">
              <small>最大收盘回撤</small>
              <b>{report.common > 1 ? pct(report.drawdown?.change) : '—'}</b>
            </div>
            <div>
              <small>共同收盘</small>
              <b>
                {report.common} <em>日</em>
              </b>
            </div>
          </div>
          <Curves report={report} index={index} pick={setIndex} window={window} />
          {report.factorModel && <FactorRiskPanel model={report.factorModel} subject={modeName[report.mode] + ' · 固定份额组合净值'} />}
        </>
      )}
      {!last && (
        <div className="sb-empty">
          <h3>尚无共同收盘记录</h3>
          <p>可以换一组有重叠日期的策略，或等模拟账户完成收盘估值后再查看。</p>
        </div>
      )}
      <section className="sb-panel">
        <header>
          <h3>策略贡献</h3>
          <small>首个共同收盘配置，此后权重随净值变化</small>
        </header>
        <table>
          <thead>
            <tr>
              {['策略', '期初权重', '期末权重', '收益贡献', '已含费用 / 期初组合', '收盘样本'].map((t) => (
                <th key={t}>{t}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {report.sleeves.map((s, i) => (
              <tr key={s.version}>
                <td>
                  <i className="sb-dot" style={{ background: palette[i] }} />#{s.version} {s.name}
                </td>
                <td>{pct(s.initial)}</td>
                <td>{pct(s.final)}</td>
                <td>{pp(s.contribution)}</td>
                <td>{pct(s.feeRate)}</td>
                <td>{s.observed} 日</td>
              </tr>
            ))}
          </tbody>
        </table>
        <details>
          <summary>数据覆盖与计算口径</summary>
          <p>
            净值从首个共同收盘归一为
            1，包含原账户费用与成交价中的滑点。手续费按相同持有份额折算。两次收盘之间有缺口时，该段仅计入跨期净值变化。缺少费用明细的旧账本保留净值，费用留空。
          </p>
          {last && (
            <p>
              沪深 300 收盘净值覆盖 {report.curve.filter((p) => p.benchmark !== null).length} / {report.common}{' '}
              个共同日期。
            </p>
          )}
          {report.sleeves.map((s) => (
            <p key={s.version}>
              #{s.version}　{s.first ?? '暂无收盘'}
              {s.last && ' 至 ' + s.last}　
              {s.missing.length
                ? '缺少收盘 ' + s.missing.join('、')
                : report.common
                  ? '共同区间内无缺失收盘'
                  : '尚无共同区间'}
              {s.missedBars ? '　期间漏跑 ' + s.missedBars + ' 根行情' : ''}
            </p>
          ))}
        </details>
      </section>
      {last && (
        <>
          <div className="sb-split">
            <Attribution
              report={report}
              definition={definition}
              inspect={inspect}
              window={window}
              setWindow={setWindow}
            />
            <section className="sb-panel">
              <header>
                <h3>策略是否同涨同跌</h3>
              </header>
              {report.pairs?.map((p) => (
                <div className="sb-impact" key={p.left + '-' + p.right}>
                  <span>
                    #{p.left} × #{p.right}
                  </span>
                  <span>同跌 {p.bothDown} 日</span>
                  <b>相关 {p.rho?.toFixed(2) ?? '—'}</b>
                </div>
              ))}
              <p>以 {report.dailySamples} 对连续收盘计算日收益；样本不足或收益无波动时，相关系数留空。</p>
            </section>
          </div>
          <div className="sb-position-controls">
            <label>
              持仓估值日{' '}
              <select value={day} onChange={(e) => inspect(e.target.value)}>
                {report.curve.map((p) => (
                  <option key={p.day}>{p.day}</option>
                ))}
              </select>
            </label>
            <button
              disabled={pending || day === report.curve[index].day}
              onClick={() => inspect(report.curve[index].day)}
            >
              查看光标日持仓
            </button>
          </div>
          {pending ? (
            <p role="status">正在核对 {day} 的持仓…</p>
          ) : error ? (
            <p role="alert">{error}</p>
          ) : (
            exposure && <Positions value={exposure} />
          )}
        </>
      )}
    </>
  );
}

export function StrategyBasket({ onBack }: { onBack: () => void }) {
  const [catalog, setCatalog] = useState<Catalog>();
  const [draft, setDraft] = useState<Definition>();
  const [active, setActive] = useState<Definition>();
  const [report, setReport] = useState<Report>();
  const [error, setError] = useState('');
  const [note, setNote] = useState('');
  const [saving, setSaving] = useState(false);
  const [loading, setLoading] = useState(false);
  const [reload, setReload] = useState(0);
  useEffect(() => {
    const ctrl = new AbortController();
    setError('');
    api<Catalog>(endpoint, { signal: ctrl.signal })
      .then((c) => {
        if (ctrl.signal.aborted) {
          return;
        }
        setCatalog(c);
        const d = defaults('HISTORY', c.sources);
        setDraft(d);
        if (d.sleeves.length >= 2) {
          setActive(d);
        }
      })
      .catch((e) => {
        if (!ctrl.signal.aborted) {
          setError(errorText(e));
        }
      });
    return () => ctrl.abort();
  }, [reload]);
  useEffect(() => {
    if (!active) {
      setLoading(false);
      return;
    }
    const ctrl = new AbortController();
    setLoading(true);
    setReport(undefined);
    setError('');
    post<Report>('/observe', active, ctrl.signal)
      .then((r) => {
        if (!ctrl.signal.aborted) {
          setReport(r);
        }
      })
      .catch((e) => {
        if (!ctrl.signal.aborted) {
          setError(errorText(e));
        }
      })
      .finally(() => {
        if (!ctrl.signal.aborted) {
          setLoading(false);
        }
      });
    return () => ctrl.abort();
  }, [active]);
  const apply = (d: Definition) => {
    setDraft(d);
    setActive(d.sleeves.length >= 2 ? { ...d } : undefined);
    setReport(undefined);
    setNote('');
    setError('');
  };
  async function save() {
    if (!active) {
      return;
    }
    setSaving(true);
    setNote('');
    try {
      const saved = await post<Saved>('/save', active);
      setCatalog((c) => c && { ...c, saved: [saved, ...c.saved.filter((x) => x.id !== saved.id)] });
      setNote('已保存为观察组合 #' + saved.id);
    } catch (e) {
      setNote(errorText(e));
    } finally {
      setSaving(false);
    }
  }
  const sources =
    catalog?.sources.filter((s) => (draft?.mode === 'FORWARD' ? s.account : s.historyDays > 0)) ?? [];
  const total = draft?.sleeves.reduce((sum, s) => sum + s.bps, 0) ?? 0;
  const valid = draft && draft.sleeves.length >= 2 && draft.sleeves.every((s) => s.bps > 0) && total === 10000;
  const dirty = JSON.stringify(draft) !== JSON.stringify(active);
  return (
    <section className="sb-work" aria-label="多策略组合观察">
      <div className="sb-heading">
        <div className="pr-heading-left">
          <div className="pr-heading-row">
            <span className="pr-kicker">STRATEGY BASKET</span>
            <h2>多策略组合观察</h2>
          </div>
          <p className="pr-heading-sub">把独立账本放在同一起点，查看组合净值、持仓穿透重叠与回撤来源。</p>
        </div>
        <div className="sb-head-actions">
          {catalog && draft && (
            <div className="sb-switch">
              {(['HISTORY', 'FORWARD'] as Mode[]).map((m) => (
                <button
                  key={m}
                  aria-pressed={draft.mode === m}
                  onClick={() => apply(defaults(m, catalog.sources))}
                >
                  {modeName[m]}
                </button>
              ))}
            </div>
          )}
          <button type="button" className="sb-back" onClick={onBack}>
            ← 研究总览
          </button>
        </div>
      </div>
      <div className="sb-studio-grid">
        {/* Left Sticky Strategy Allocation Rail */}
        <aside className="sb-rail" aria-label="策略组合配置栏">
          {catalog && draft ? (
            <div className="sb-config">
              <header>
                <span className="pf-rail-title">01 · 期初配置</span>
                {catalog.saved.length > 0 && (
                  <select
                    aria-label="已保存的组合"
                    value=""
                    onChange={(e) => {
                      const d = catalog.saved.find((s) => s.id === +e.target.value);
                      if (d) {
                        apply({ mode: d.mode, sleeves: d.sleeves });
                      }
                    }}
                  >
                    <option value="">打开已保存组合</option>
                    {catalog.saved.map((s) => (
                      <option value={s.id} key={s.id}>
                        #{s.id} {modeName[s.mode]} ·{' '}
                        {s.sleeves.map((v) => '#' + v.version + ' ' + v.bps / 100 + '%').join(' / ')}
                      </option>
                    ))}
                  </select>
                )}
              </header>

              {/* Live Proportional Stacked Allocation Bar */}
              <div className="sb-weight-bar" aria-hidden="true">
                {draft.sleeves.map((s, i) => (
                  <i
                    key={i}
                    style={{
                      width: `${total > 0 ? (s.bps / total) * 100 : 0}%`,
                      background: palette[i % palette.length],
                    }}
                  />
                ))}
              </div>

              <div className="sb-alloc">
                {draft.sleeves.map((s, i) => (
                  <div key={i} className="sb-slot" style={{ borderLeftColor: palette[i] }}>
                    <select
                      aria-label={'策略 ' + (i + 1)}
                      value={s.version}
                      onChange={(e) =>
                        setDraft({
                          ...draft,
                          sleeves: draft.sleeves.map((v, j) => (j === i ? { ...v, version: +e.target.value } : v)),
                        })
                      }
                    >
                      {sources.map((v) => (
                        <option
                          key={v.id}
                          value={v.id}
                          disabled={draft.sleeves.some((a, j) => j !== i && a.version === v.id)}
                        >
                          #{v.id} {v.name}
                        </option>
                      ))}
                    </select>
                    <div className="sb-slot-foot">
                      <label>
                        <input
                          aria-label={'策略 ' + (i + 1) + ' 权重'}
                          type="number"
                          min=".01"
                          max="100"
                          step=".01"
                          value={s.bps ? s.bps / 100 : ''}
                          onChange={(e) =>
                            setDraft({
                              ...draft,
                              sleeves: draft.sleeves.map((v, j) =>
                                j === i ? { ...v, bps: Math.round(Number(e.target.value) * 100) } : v,
                              ),
                            })
                          }
                        />
                        <span>%</span>
                      </label>
                      {draft.sleeves.length > 2 && (
                        <button
                          type="button"
                          aria-label={'移除策略 ' + (i + 1)}
                          onClick={() =>
                            setDraft({
                              ...draft,
                              sleeves: equal(draft.sleeves.filter((_, j) => i !== j).map((v) => v.version)),
                            })
                          }
                        >
                          ×
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>

              <div className="sb-rail-meta">
                <span>
                  合计 <b className={total === 10000 ? 'is-ok' : 'is-warn'}>{(total / 100).toFixed(2)}%</b>
                  {dirty ? ' · 待计算' : ''}
                </span>
                <div className="sb-rail-mini-btns">
                  <button
                    type="button"
                    disabled={draft.sleeves.length >= 4 || draft.sleeves.length >= sources.length}
                    onClick={() => {
                      const next = sources.find((v) => !draft.sleeves.some((s) => s.version === v.id));
                      if (next) {
                        setDraft({ ...draft, sleeves: equal([...draft.sleeves.map((v) => v.version), next.id]) });
                      }
                    }}
                  >
                    ＋ 加入策略
                  </button>
                  <button type="button" onClick={() => setDraft({ ...draft, sleeves: equal(draft.sleeves.map((v) => v.version)) })}>
                    等权分配
                  </button>
                </div>
              </div>

              <div className="sb-rail-cta">
                <button type="button" className="sb-accent" disabled={!valid || loading} onClick={() => apply(draft)}>
                  计算组合
                </button>
                <button type="button" disabled={!report || dirty || saving} onClick={save}>
                  {saving ? '保存中…' : '保存组合'}
                </button>
              </div>
              {note && <small className="sb-note" role="status">{note}</small>}
              {draft.sleeves.length >= 2 &&
                draft.sleeves.every(
                  (s) =>
                    sources.find((v) => v.id === s.version)?.family &&
                    sources.find((v) => v.id === s.version)?.family ===
                      sources.find((v) => v.id === draft.sleeves[0].version)?.family,
                ) && <p className="sb-family-hint">所选版本属于同一策略家族，比较结果包含规则或仓位配置的差异。</p>}
            </div>
          ) : (
            !error && <p className="pr-loading-card" role="status">正在读取策略账本…</p>
          )}
        </aside>

        {/* Right Full-Height Live Portfolio Lab Canvas */}
        <div className="sb-canvas">
          {dirty && report && <p className="pr-loading-card">下方仍显示上次计算的组合。调整完成后点击「计算组合」更新结果。</p>}
          {loading && <p className="pr-loading-card" role="status">正在对齐收盘并核对各策略账本…</p>}
          {error && (
            <div className="pr-alert-card" role="alert">
              <div className="pr-alert-copy">
                <strong>组合账本读取失败</strong>
                <small>{error}</small>
              </div>
              <button type="button" onClick={() => (active ? setActive({ ...active }) : setReload((x) => x + 1))}>重试</button>
            </div>
          )}
          {report && active && <Results key={JSON.stringify(active)} report={report} definition={active} />}
          {draft && catalog && (
            <PortfolioAllocation
              key={'allocation-' + JSON.stringify(draft)}
              source={draft.mode}
              names={Object.fromEntries(sources.map(s => [String(s.id), s.name + ' · #' + s.id]))}
              initial={draft.sleeves.map(s => ({ key: String(s.version), weight: s.bps / 100 }))}
            />
          )}
        </div>
      </div>
    </section>
  );
}
