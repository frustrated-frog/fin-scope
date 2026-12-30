import { useEffect, useMemo, useState, type ReactNode } from 'react';
import {
  amount as formatTurnover,
  finite,
  ratio as formatBreadthRatio,
} from '../market-pulse/panoramaModel';
import type { AlphaAccount } from './alphaCatalog';
import { useAccountMonitors } from './accountMonitors';
import { DeskAccounts, DeskMarkets, useDeskMarketPulse } from './DeskMonitors';
import { ExperimentReturnChart } from './ExperimentReturnChart';
import {
  checkTimeline,
  sessionText,
  useMinuteExecution,
  verdict,
} from './minuteExecutionReport';
import { lifecycleLabel, type PaperVersion } from './PaperLab';
import { DayLesson, type ReadyLedger } from './PerformanceLedger';
import {
  alignedLedgers,
  amount,
  featured,
  frequency,
  ledgerCurve,
  listedBacktest,
  pct,
  type DeskPair,
} from './deskPerformance';
import './QuantHome.css';
import './QuantDesk.css';

function versionLabel(v: PaperVersion) {
  return `#${v.id} · ${v.spec.rule.name}${frequency(v) ? ` · ${frequency(v)}` : ''}`;
}

function Figures({ ledger }: { ledger?: ReadyLedger }) {
  const netReturn = ledger && ledger.opening > 0 ? ledger.net / ledger.opening : null;
  const feeRate = ledger && ledger.opening > 0 && ledger.fees != null ? ledger.fees / ledger.opening : null;
  const rows = [
    {
      label: '区间净损益',
      value: amount(ledger?.net ?? null, true),
      unit: '元',
      sign: ledger?.net,
      sub: netReturn != null ? `扣费收益 ${pct(netReturn)}` : '等待账本',
    },
    {
      label: '相对沪深300',
      value: amount(ledger?.gap ?? null, true),
      unit: '元',
      sign: ledger?.gap,
      sub: ledger ? `同期基准 ${amount(ledger.market, true)} 元` : '收盘对齐',
    },
    {
      label: '收盘最大回撤',
      value: ledger ? pct(-ledger.maxDrawdown) : '—',
      unit: '',
      tone: 'drawdown' as const,
      sub: ledger ? `共 ${ledger.rows.length} 个交易段` : '收盘口径',
    },
    {
      label: '区间交易费用',
      value: amount(ledger?.fees ?? null),
      unit: '元',
      tone: 'neutral' as const,
      sub: feeRate != null ? `占期初 ${(feeRate * 100).toFixed(2)}%` : '含佣金印花税',
    },
  ];
  return (
    <dl className="qd-figures">
      {rows.map((row) => (
        <div
          key={row.label}
          className={row.tone ? `is-${row.tone}` : undefined}
          data-sign={row.sign != null ? Math.sign(row.sign) : undefined}
        >
          <dt>{row.label}</dt>
          <dd data-sign={row.sign != null ? Math.sign(row.sign) : undefined}>
            {row.value}
            {row.unit && <small>{row.unit}</small>}
          </dd>
          <span className="qd-figure-sub">{row.sub}</span>
        </div>
      ))}
    </dl>
  );
}

function CompareTable({
  main,
  reference,
  current,
  base,
  onOpen,
}: {
  main: PaperVersion;
  reference?: PaperVersion;
  current: ReadyLedger;
  base?: ReadyLedger;
  onOpen: (id: number) => void;
}) {
  const rows = [
    { version: main, result: current },
    ...(reference && base ? [{ version: reference, result: base }] : []),
  ];
  return (
    <section className="qd-panel qd-table">
      <header className="qd-panel-head">
        <div className="qd-head-title">
          <span className="qd-kicker">BENCHMARK MATRIX</span>
          <h4>实验对照</h4>
        </div>
        <small>
          {current.start} — {current.end} · 收盘至收盘
        </small>
      </header>
      <div className="qd-table-scroll">
        <table>
          <thead>
            <tr>
              {['实验', '扣费收益率', '净损益 / 元', '沪深300 / 元¹', '交易费用 / 元', '最大回撤'].map((title) => (
                <th key={title}>{title}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map(({ version, result }, i) => (
              <tr key={version.id}>
                <th scope="row">
                  <button type="button" onClick={() => onOpen(version.id)}>
                    <i data-base={i === 1} />
                    <span className="qd-id-pill">#{version.id}</span>
                    <b>{frequency(version) || version.spec.rule.name}</b>
                    <em>↗</em>
                  </button>
                </th>
                <td data-sign={Math.sign(result.net)}>{pct(result.net / result.opening)}</td>
                <td data-sign={Math.sign(result.net)}>{amount(result.net, true)}</td>
                <td data-sign={Math.sign(result.market ?? 0)}>{amount(result.market, true)}</td>
                <td>{amount(result.fees)}</td>
                <td className="is-drawdown">{pct(-result.maxDrawdown)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <small>¹ 用各实验期初权益持有沪深300的同期损益。</small>
    </section>
  );
}

function DayStrip({ current, id }: { current: ReadyLedger; id: number }) {
  const [selected, setSelected] = useState(current.end);
  const entry = current.rows.find((row) => row.end === selected) ?? current.rows[current.rows.length - 1];
  if (!entry) {
    return null;
  }
  const largest = Math.max(0.01, ...current.rows.map((r) => Math.abs(r.net)));
  const winDays = current.rows.filter((r) => r.net > 0).length;
  const path =
    `/api/quant/paper/versions/${id}/performance-ledger/lesson?source=HISTORY&start=` +
    `${current.start}&end=${current.end}&day=${entry.end}`;

  return (
    <section className="qd-panel qd-days">
      <header className="qd-panel-head">
        <div className="qd-head-title">
          <span className="qd-kicker">PERIOD ATTRIBUTION</span>
          <h4>逐段损益</h4>
        </div>
        <small>
          #{id} · 盈利段 {winDays} / {current.rows.length} · 点击柱线查看区间变化
        </small>
      </header>
      <div className="qd-bars-stage">
        <div className="qd-bars-axis" aria-hidden="true">
          <span>+{Math.round(largest)}</span>
          <span>0</span>
          <span>-{Math.round(largest)}</span>
        </div>
        <div className="qd-bars">
          {current.rows.map((r) => (
            <button
              type="button"
              key={r.end}
              aria-label={`${r.end} 损益 ${amount(r.net, true)} 元`}
              aria-pressed={r.end === entry.end}
              onClick={() => setSelected(r.end)}
              title={`${r.end}  ${amount(r.net, true)} 元`}
            >
              <i
                data-loss={r.net < 0}
                style={{ height: `${Math.max(4, (Math.abs(r.net) / largest) * 44)}%` }}
              />
            </button>
          ))}
        </div>
      </div>
      <div className="qd-day-info">
        <time>
          {entry.start.slice(5)} → {entry.end.slice(5)}
        </time>
        <span>
          净损益 <b data-sign={Math.sign(entry.net)}>{amount(entry.net, true)} 元</b>
        </span>
        <span>
          费用 <b>{amount(entry.fees)} 元</b>
        </span>
        <span>
          成交 <b>{entry.fills ?? '—'} 笔</b>
        </span>
      </div>
      <DayLesson key={path} path={path} />
    </section>
  );
}

export function QuantHome({
  research,
  catalog,
  dailyCount,
  dailyStrategies,
  alphaAccounts = [],
  alphaVersionsCount = 0,
  runningTotal,
  factorCount = 0,
  datasetReadyCount = 0,
  onBuild,
  onFactors,
  onAI,
  onAccount,
  onAlphaAccount,
  onVersion,
  onLab,
  onAttribution,
  onLearning,
  onMinuteExecution,
  onPortfolioRisk,
  onMarkets,
}: {
  research?: ReactNode;
  catalog: { rows: PaperVersion[]; loading: boolean; error: string; refresh: () => void };
  dailyCount: number;
  dailyStrategies: number;
  alphaAccounts?: AlphaAccount[];
  alphaVersionsCount?: number;
  runningTotal?: number;
  factorCount?: number;
  datasetReadyCount?: number;
  onBuild: () => void;
  onFactors: () => void;
  onAI: () => void;
  onAccount: (id: number, day?: string) => void;
  onAlphaAccount?: (id: string, day?: string) => void;
  onAttribution: (id: number) => void;
  onLearning: () => void;
  onVersion: (id: number) => void;
  onLab: () => void;
  onMinuteExecution?: () => void;
  onPortfolioRisk?: () => void;
  onMarkets?: () => void;
}) {
  const [selected, select] = useState<number>();
  const [baseChoice, selectBase] = useState<number>();
  const [revision, retry] = useState(0);

  const backtests = catalog.rows.filter(listedBacktest);
  const version = backtests.find((v) => v.id === selected) ?? featured(backtests);
  const baseVersion = backtests.find(
    (v) => v.id === (baseChoice ?? version?.comparisonId) && v.id !== version?.id,
  );
  const accounts = useMemo(
    () => catalog.rows.filter((v) => lifecycleLabel(v) === '模拟中'),
    [catalog.rows],
  );
  const runningAlphaCount = useMemo(
    () => alphaAccounts.filter((a) => a.lifecycle === 'RUNNING' || !a.lifecycle).length,
    [alphaAccounts],
  );
  const totalActiveAccounts = runningTotal ?? accounts.length + runningAlphaCount;

  const accountSnapshots = useAccountMonitors(accounts);
  const marketPulse = useDeskMarketPulse();
  const minuteAudit = useMinuteExecution('', '');

  const [record, setRecord] = useState<{ key: string; pair?: DeskPair; error?: string }>();
  const id = version?.id;
  const baseId = baseVersion?.id;
  const key = [id, baseId, revision].join('/');

  useEffect(() => {
    if (!id) {
      return;
    }
    const ctrl = new AbortController();
    alignedLedgers(id, baseId, ctrl.signal)
      .then((pair) => {
        if (!ctrl.signal.aborted) {
          setRecord({ key, pair });
        }
      })
      .catch((err) => {
        if (!ctrl.signal.aborted) {
          setRecord({ key, error: err instanceof Error ? err.message : '账本读取失败' });
        }
      });
    return () => ctrl.abort();
  }, [id, baseId, key]);

  const result = record?.key === key ? record : undefined;
  const current = result?.pair?.current;
  const base = result?.pair?.base;
  const diff =
    base && current && Math.abs(current.opening - base.opening) < 0.005 ? current.net - base.net : null;
  const saved =
    diff !== null && base?.fees != null && current?.fees != null ? base.fees - current.fees : null;

  const fleetAggregate = useMemo(() => {
    let pnl = 0;
    let measured = 0;
    let wins = 0;
    let losses = 0;
    for (const acc of accounts) {
      const s = accountSnapshots[acc.id];
      if (s?.pnl != null && Number.isFinite(s.pnl)) {
        measured += 1;
        pnl += s.pnl;
        if (s.pnl > 0.005) {
          wins += 1;
        } else if (s.pnl < -0.005) {
          losses += 1;
        }
      }
    }
    return { pnl, measured, wins, losses };
  }, [accounts, accountSnapshots]);

  const auditSummary = useMemo(() => {
    const state = minuteAudit.report;
    const rep = state?.report;
    if (!state || !rep) {
      return null;
    }
    const { timing } = checkTimeline(state, rep);
    const onTimeCount = [...timing.values()].filter((t) => t === 'ON_TIME').length;
    const totalSlots = rep.windows.length;
    const label =
      rep.result === 'VERIFIED' && rep.session ? sessionText(rep.session) : verdict[rep.result];
    const ok = rep.result === 'VERIFIED' && rep.session === 'VERIFIED';
    return {
      day: rep.day,
      onTimeCount,
      totalSlots,
      pct: totalSlots > 0 ? Math.round((onTimeCount / totalSlots) * 100) : 0,
      label,
      ok,
      verdictText: verdict[rep.result],
    };
  }, [minuteAudit.report]);

  const totalStrategies = catalog.rows.length + alphaVersionsCount + dailyStrategies;
  const totalExperiments = backtests.length + dailyCount;
  const todayLabel = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai' }).format(new Date());

  const capabilityCards: { code: string; label: string; desc: string; onClick: () => void }[] = [
    { code: '01 · BLD', label: '构建策略', desc: '经典模板与自定义规则编排', onClick: onBuild },
    { code: '02 · FAC', label: '研究因子', desc: '多因子检验、IC 诊断与衰减', onClick: onFactors },
    { code: '03 · AI', label: 'AI 写策略', desc: '自然语言假设转受限 DSL', onClick: onAI },
    {
      code: '04 · ATT',
      label: '收益归因',
      desc: '拆解选股、换手与费用拖累',
      onClick: () => (version ? onAttribution(version.id) : onLab()),
    },
    { code: '05 · LAB', label: '实验档案', desc: '全部历史回测与参数对比', onClick: onLab },
    {
      code: '06 · RSK',
      label: '组合与风险',
      desc: '持仓暴露、回撤压力与风控',
      onClick: onPortfolioRisk ?? onLab,
    },
    {
      code: '07 · AUD',
      label: '盘中验收',
      desc: '48 窗收线热力图与逐户核对',
      onClick: onMinuteExecution ?? onLab,
    },
    { code: '08 · LRN', label: '量化学习', desc: '体系化研究路径与情景课堂', onClick: onLearning },
  ];

  const headline = marketPulse.history?.headline;

  return (
    <div className="quant-desk">
      {/* Band 1: Executive Command Hero + 6-Pillar Platform Telemetry */}
      <section className="qd-hero" aria-label="量化研究总览指挥台">
        <div className="qd-hero-top">
          <div className="qd-hero-brand">
            <div className="qd-hero-eyebrow">
              <span className="qd-pulse-dot" aria-hidden="true" />
              <span className="qd-eyebrow-tag">QUANT COMMAND</span>
              <span className="qd-eyebrow-date">{auditSummary?.day ?? todayLabel} · A-SHARE DESK</span>
            </div>
            <h3>研究总览</h3>
            <p className="qd-hero-sub">
              {headline || '覆盖多因子研究、历史回测对照、盘中五分钟自动验收与实盘模拟舰队的一体化研究指挥台。'}
            </p>
          </div>
          <div className="qd-hero-actions">
            <button type="button" className="qd-cta-primary" onClick={onAI}>
              ＋ 新建策略实验
            </button>
            <button type="button" className="qd-cta-ghost" onClick={onFactors}>
              因子实验室
            </button>
            {onMinuteExecution && (
              <button type="button" className="qd-cta-ghost" onClick={onMinuteExecution}>
                盘中验收
              </button>
            )}
            <button type="button" className="qd-cta-ghost" onClick={onLab}>
              实验档案
            </button>
          </div>
        </div>

        <div className="qd-telemetry-grid">
          <article className="qd-tele-card is-accent">
            <div className="qd-tele-head">
              <span>运行账户</span>
              <i className="qd-tele-dot is-live" aria-hidden="true" />
            </div>
            <strong>{catalog.loading || catalog.error ? '—' : totalActiveAccounts}</strong>
            <small>
              普通模拟 {accounts.length} · AI 研究 {runningAlphaCount}
            </small>
            <span className="qd-tele-rail" aria-hidden="true">
              <b style={{ width: totalActiveAccounts > 0 ? '100%' : '0%' }} />
            </span>
          </article>

          <article className="qd-tele-card">
            <div className="qd-tele-head">
              <span>策略版本</span>
              <small className="qd-mono-tag">LIB</small>
            </div>
            <strong>{catalog.loading || catalog.error ? '—' : totalStrategies}</strong>
            <small>
              登记因子 {factorCount || '—'} · 就绪数据 {datasetReadyCount || '—'}
            </small>
            <span className="qd-tele-rail" aria-hidden="true">
              <b style={{ width: totalStrategies > 0 ? '78%' : '0%' }} />
            </span>
          </article>

          <article className="qd-tele-card">
            <div className="qd-tele-head">
              <span>历史实验</span>
              <small className="qd-mono-tag">BKT</small>
            </div>
            <strong>{catalog.loading || catalog.error ? '—' : totalExperiments}</strong>
            <small>
              盘中规则 {backtests.length} · 日频多因子 {dailyCount}
            </small>
            <span className="qd-tele-rail" aria-hidden="true">
              <b style={{ width: totalExperiments > 0 ? '68%' : '0%' }} />
            </span>
          </article>

          <button
            type="button"
            className={`qd-tele-card is-clickable${auditSummary && !auditSummary.ok ? ' is-warn' : ''}`}
            onClick={onMinuteExecution}
            disabled={!onMinuteExecution}
          >
            <div className="qd-tele-head">
              <span>盘中自动验收</span>
              <small className={`qd-mono-tag${auditSummary && !auditSummary.ok ? ' is-warn' : ' is-ok'}`}>
                {auditSummary ? auditSummary.label : 'SYNC'}
              </small>
            </div>
            <strong>
              {auditSummary ? `${auditSummary.onTimeCount} / ${auditSummary.totalSlots}` : '—'}
            </strong>
            <small>
              {auditSummary ? `${auditSummary.verdictText} · 点击进入 48 窗热力图 ↗` : '正在同步验收快照…'}
            </small>
            <span className="qd-tele-rail" aria-hidden="true">
              <b style={{ width: `${auditSummary?.pct ?? 0}%` }} />
            </span>
          </button>

          <article className="qd-tele-card" data-sign={Math.sign(fleetAggregate.pnl)}>
            <div className="qd-tele-head">
              <span>模拟舰队今日盈亏</span>
              <small className="qd-mono-tag">PNL</small>
            </div>
            <strong data-sign={Math.sign(fleetAggregate.pnl)}>
              {fleetAggregate.measured ? amount(fleetAggregate.pnl, true) : '—'}
              {fleetAggregate.measured > 0 && <em>元</em>}
            </strong>
            <small>
              {fleetAggregate.measured > 0
                ? `已统计 ${fleetAggregate.measured} 户 · 盈 ${fleetAggregate.wins} / 亏 ${fleetAggregate.losses}`
                : accounts.length > 0
                  ? `正在聚合 ${accounts.length} 户实时盈亏…`
                  : '暂无运行中的模拟账户'}
            </small>
            <span className="qd-tele-rail" aria-hidden="true">
              <b
                data-sign={Math.sign(fleetAggregate.pnl)}
                style={{
                  width: fleetAggregate.measured
                    ? `${Math.max(12, (fleetAggregate.wins / fleetAggregate.measured) * 100)}%`
                    : '0%',
                }}
              />
            </span>
          </article>

          <article className="qd-tele-card">
            <div className="qd-tele-head">
              <span>市场宽度与量能</span>
              <small className="qd-mono-tag">MKT</small>
            </div>
            <strong>
              {finite(marketPulse.history?.advanceRatio)
                ? formatBreadthRatio(marketPulse.history?.advanceRatio)
                : '—'}
            </strong>
            <small>
              成交 {formatTurnover(marketPulse.history?.totalAmount)} · MA20{' '}
              {formatBreadthRatio(marketPulse.history?.ma20Ratio)}
            </small>
            <span className="qd-tele-rail" aria-hidden="true">
              <b
                style={{
                  width: finite(marketPulse.history?.advanceRatio)
                    ? `${Math.round(marketPulse.history!.advanceRatio! * 100)}%`
                    : '0%',
                }}
              />
            </span>
          </article>
        </div>
      </section>

      {catalog.error && (
        <p className="qd-alert" role="alert">
          {catalog.error}
          <button type="button" onClick={catalog.refresh}>
            重新读取
          </button>
        </p>
      )}

      {/* Band 2: Full-Width Live Market & Sector Pulse Ribbon */}
      <DeskMarkets pulse={marketPulse} onOpenMarkets={onMarkets} />

      {/* Band 3: Twin-Core Operations Deck (Backtest Observatory + Live Simulation Fleet) */}
      <div className="qd-ops-grid">
        <div className="qd-analysis">
          <section className="qd-panel qd-focus">
            <header className="qd-panel-head">
              <div className="qd-head-title">
                <span className="qd-kicker">BACKTEST OBSERVATORY</span>
                <h4>历史回测</h4>
              </div>
              <div className="qd-head-right">
                <span className="qd-range">
                  {current ? `${current.start} — ${current.end}` : '收盘账本'}
                </span>
                {version && (
                  <>
                    <button type="button" className="qd-head-btn" onClick={() => onAttribution(version.id)}>
                      收益归因
                    </button>
                    <button type="button" className="qd-head-btn is-primary" onClick={() => onVersion(version.id)}>
                      回测详情 ↗
                    </button>
                  </>
                )}
              </div>
            </header>

            <div className="qd-focus-bar">
              <div className="qd-focus-title">
                <h4>{version?.spec.rule.name ?? '实验表现'}</h4>
                {version && (
                  <span className="qd-version-badge">
                    #{version.id} · {frequency(version) || '自定义频率'}
                  </span>
                )}
              </div>
              {version && (
                <div className="qd-selectors">
                  <label>
                    <span>主实验</span>
                    <select
                      aria-label="切换回测实验"
                      value={version.id}
                      onChange={(e) => {
                        select(Number(e.target.value));
                        selectBase(undefined);
                      }}
                    >
                      {backtests.map((v) => (
                        <option key={v.id} value={v.id}>
                          {versionLabel(v)}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    <span>对照</span>
                    <select
                      aria-label="切换对照实验"
                      value={baseId ?? 0}
                      onChange={(e) => selectBase(Number(e.target.value))}
                    >
                      <option value={0}>仅看主实验</option>
                      {backtests
                        .filter((v) => v.id !== id)
                        .map((v) => (
                          <option key={v.id} value={v.id}>
                            {versionLabel(v)}
                          </option>
                        ))}
                    </select>
                  </label>
                </div>
              )}
            </div>

            <Figures ledger={current} />

            <div className="qd-chart-bay">
              {current && version ? (
                <ExperimentReturnChart
                  key={key}
                  points={ledgerCurve(current)}
                  capital={current.opening}
                  name={`#${id} ${frequency(version) || '主实验'}`}
                  benchmarkLabel="沪深300"
                  base={
                    base && baseVersion
                      ? {
                          curve: ledgerCurve(base),
                          capital: base.opening,
                          name: `#${baseId} ${frequency(baseVersion) || '对照'}`,
                        }
                      : undefined
                  }
                />
              ) : (
                <p className="qd-empty" role="status">
                  {result?.error ||
                    result?.pair?.notice ||
                    (version || catalog.loading ? '正在读取收盘账本…' : '暂无回测记录')}
                </p>
              )}
              {current && result?.pair?.notice && <p className="qd-empty">{result.pair.notice}</p>}
              {(result?.error || (baseVersion && !base && result?.pair)) && (
                <button type="button" className="qd-retry-btn" onClick={() => retry((n) => n + 1)}>
                  重读账本
                </button>
              )}
            </div>

            {current && base && (
              <div className="qd-finding">
                <div className="qd-finding-stat">
                  <small>较对照实验 · 扣费后</small>
                  <strong
                    data-sign={Math.sign(
                      diff ?? current.net / current.opening - base.net / base.opening,
                    )}
                  >
                    {diff === null
                      ? `${((current.net / current.opening - base.net / base.opening) * 100).toFixed(2)} 个百分点`
                      : `${amount(diff, true)} 元`}
                  </strong>
                </div>
                <p>
                  {saved !== null && diff !== null ? (
                    <>
                      费用差贡献 <b>{amount(saved, true)} 元</b>，扣费前损益差{' '}
                      <b>{amount(diff - saved, true)} 元</b>。
                    </>
                  ) : (
                    '各组收益率以各自期初收盘权益计算。'
                  )}
                  {current.net < 0 && base.net < 0 && ' 两组在该区间均亏损。'}
                </p>
              </div>
            )}
          </section>

          {current && version && (
            <div className="qd-sub-analysis">
              <CompareTable
                main={version}
                reference={baseVersion}
                current={current}
                base={base}
                onOpen={onVersion}
              />
              <DayStrip key={key} current={current} id={version.id} />
            </div>
          )}
        </div>

        <aside className="qd-sidebar">
          <DeskAccounts
            accounts={accounts}
            alphaAccounts={alphaAccounts}
            runningTotal={totalActiveAccounts}
            snapshots={accountSnapshots}
            loading={catalog.loading}
            error={catalog.error}
            onOpen={onAccount}
            onOpenAlpha={onAlphaAccount}
          />
        </aside>
      </div>

      {/* Band 4: AI Autonomous Research Intelligence + Quant Capability Matrix */}
      <div className="qd-bottom-deck">
        {research}
        <section className="qd-panel qd-capability-dock" aria-label="量化研究能力矩阵">
          <header className="qd-panel-head">
            <div className="qd-head-title">
              <span className="qd-kicker">WORKBENCH MODULES</span>
              <h4>研究工具与快速入口</h4>
            </div>
            <small>全链路一键直达</small>
          </header>
          <div className="qd-cap-grid">
            {capabilityCards.map((card) => (
              <button type="button" className="qd-cap-card" key={card.label} onClick={card.onClick}>
                <div className="qd-cap-top">
                  <span>{card.code}</span>
                  <em>↗</em>
                </div>
                <strong>{card.label}</strong>
                <small>{card.desc}</small>
              </button>
            ))}
          </div>
        </section>
      </div>
    </div>
  );
}
