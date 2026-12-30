import { useEffect, useState } from 'react';
import { amount, featured, ledgerCurve, alignedLedgers, pct } from './deskPerformance';
import { ExperimentReturnChart } from './ExperimentReturnChart';
import { ResearchBasis } from './ClassicStrategies';
import { factorDirectory } from './factorDirectory';
import { recordSettings, useRecordResults, type ResearchRecord, type ResultSeries } from './researchRecords';
import './RecordWorkbench.css';
import { liveUrl } from './alphaCatalog';
import { AlphaRuleDetail } from './AlphaAccountDetail';

type Result = ResultSeries | 'error' | null | undefined;
type QuickFilter = 'all' | 'positive' | 'beat';
type Props = {
  mode: 'catalog' | 'experiments';
  records: ResearchRecord[];
  selected?: string;
  select: (key: string) => void;
  onOpen: (record: ResearchRecord) => void;
  onAccount: (id: number) => void;
  onFactors: (id: number, key?: string) => void;
  loading: boolean;
  error: string;
  retry: () => void;
};

function Stamp({ value }: { value: string }) {
  return <i className="rw-state" data-running={value === '模拟中'}>{value}</i>;
}

function ResultValue({ value, pill = false }: { value?: number | null; pill?: boolean }) {
  const sign = Math.sign(value ?? 0);
  return <span className={pill && value != null ? 'rw-num-pill' : undefined} data-sign={sign}>{pct(value ?? null)}</span>;
}

function withRebasedBenchmark(curve: ResultSeries['curve']) {
  const base = curve[0].benchmark;
  return curve.map((row) => ({
    ...row,
    benchmark: row.benchmark != null && base != null && base > 0 ? (row.benchmark / base) * curve[0].equity : null
  }));
}

function RuleDetail({
  record,
  result,
  onOpen,
  onAccount,
  onFactors
}: Pick<Props, 'onOpen' | 'onAccount' | 'onFactors'> & { record: ResearchRecord; result: Result }) {
  const v = record.paper!;
  const signals = factorDirectory([], [v], [], []);
  const settings = recordSettings(record);
  const perf = typeof result === 'object' ? result : null;
  const forward = v.book && v.spec.capital > 0 ? v.book.equity / v.spec.capital - 1 : null;
  return (
    <section className="rw-panel rw-inspect">
      <header>
        <h4>选中策略</h4>
        <span>版本 #{v.id}</span>
      </header>
      <div className="rw-body">
        <h5>{record.name}</h5>
        <p>{v.spec.rule.hypothesis}</p>
        <dl className="rw-keyvals">
          {['股票池', '信号周期', '观察窗口', '调仓', '持股上限', '资金分配', '仓位方案', '本金']
            .filter((k) => settings[k])
            .map((k) => (
              <div key={k}>
                <dt>{k}</dt>
                <dd>{settings[k]}</dd>
              </div>
            ))}
        </dl>
        <h6>选股因子与计算规则</h6>
        {v.spec.rule.kind === 'python' && v.spec.rule.recipe && <ResearchBasis recipe={v.spec.rule.recipe} />}
        <div className="rw-signals">
          {signals.map((s) => (
            <button key={s.key} type="button" onClick={() => onFactors(v.id, s.key)}>
              <b>{s.name} ↗</b>
              <span>{s.formula}</span>
            </button>
          ))}
        </div>
        <dl className="rw-pair-stats">
          <div>
            <dt>历史扣费收益</dt>
            <dd><ResultValue value={perf?.net} /></dd>
          </div>
          <div>
            <dt>模拟累计收益</dt>
            <dd>{v.started ? <ResultValue value={forward} /> : '未启动'}</dd>
          </div>
        </dl>
        {perf && perf.curve.length > 1 && (
          <div className="rw-inspect-curve">
            <ExperimentReturnChart
              points={withRebasedBenchmark(perf.curve)}
              capital={perf.curve[0].equity}
              name="历史收盘"
              benchmarkLabel={perf.benchmark}
            />
            <div>
              <span>最大回撤 <b>{pct(perf.drawdown == null ? null : -perf.drawdown)}</b></span>
              <span>累计费用 <b>{amount(perf.fees)} 元</b></span>
            </div>
          </div>
        )}
        <div className="rw-actions">
          {v.hasBacktest !== false && <button onClick={() => onOpen(record)}>回测详情 ↗</button>}
          {v.started && <button onClick={() => onAccount(v.id)}>模拟账户 #{v.id} ↗</button>}
        </div>
      </div>
    </section>
  );
}

function ParameterDiff({ a, b }: { a: ResearchRecord; b?: ResearchRecord }) {
  const current = recordSettings(a);
  const other = b ? recordSettings(b) : {};
  const keys = [...new Set([...Object.keys(current), ...Object.keys(other)])].filter((k) => !b || current[k] !== other[k]);
  return (
    <section className="rw-panel rw-params">
      <header>
        <h4>{b ? '登记参数差异' : '实验参数'}</h4>
        <span className="rw-tag-mono">{b ? `#${a.id} / #${b.id}` : `#${a.id}`}</span>
      </header>
      {keys.length ? (
        <div className="rw-table-wrap">
          <table>
            <thead>
              <tr>
                <th>参数</th>
                <th>主实验</th>
                {b && <th>对照</th>}
              </tr>
            </thead>
            <tbody>
              {keys.map((k) => (
                <tr key={k}>
                  <th>{k}</th>
                  <td>{current[k] ?? '—'}</td>
                  {b && <td>{other[k] ?? '—'}</td>}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p>表中登记参数相同。可在回测详情核对策略代码、行情快照和执行规则。</p>
      )}
    </section>
  );
}

function intervalReturn(points: ResultSeries['curve']) {
  return points[points.length - 1].equity / points[0].equity - 1;
}

function closeDrawdown(points: ResultSeries['curve']) {
  let peak = points[0].equity;
  let lowest = 0;
  for (const point of points) {
    peak = Math.max(peak, point.equity);
    lowest = Math.min(lowest, point.equity / peak - 1);
  }
  return lowest;
}

function IntervalTable({ main, base, fees }: { main: ResultSeries['curve']; base: ResultSeries['curve']; fees?: [number, number] }) {
  const rows = [
    { name: '扣费收益', a: intervalReturn(main), b: intervalReturn(base) },
    { name: '收盘最大回撤', a: closeDrawdown(main), b: closeDrawdown(base) }
  ];
  return (
    <section className="rw-panel rw-params rw-interval">
      <header>
        <h4>共同区间表现</h4>
        <span>差值为主实验减对照</span>
      </header>
      <div className="rw-table-wrap">
        <table>
          <thead>
            <tr>
              <th>指标</th>
              <th>主实验</th>
              <th>对照</th>
              <th>差值</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.name}>
                <th>{row.name}</th>
                <td><ResultValue value={row.a} /></td>
                <td><ResultValue value={row.b} /></td>
                <td data-sign={Math.sign(row.a - row.b)}>
                  <span className="rw-delta-chip" data-sign={Math.sign(row.a - row.b)}>
                    {amount((row.a - row.b) * 100, true)} 个百分点
                  </span>
                </td>
              </tr>
            ))}
            {fees && (
              <tr>
                <th>费用（元）</th>
                <td>{amount(fees[0])}</td>
                <td>{amount(fees[1])}</td>
                <td>{amount(fees[0] - fees[1], true)}</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function Comparison({ a, b, results }: { a: ResearchRecord; b?: ResearchRecord; results: Record<string, Result> }) {
  const [aligned, setAligned] = useState<{
    key: string;
    a?: ResultSeries['curve'];
    b?: ResultSeries['curve'];
    fees?: [number, number];
    notice?: string;
  }>();
  const [attempt, retry] = useState(0);
  const key = `${a.key}/${b?.key ?? ''}/${attempt}`;
  const first = results[a.key];
  const second = b && results[b.key];
  const paperPair = !!a.paper && !!b?.paper;
  const primary = first && first !== 'error' ? first : undefined;
  const secondary = second && second !== 'error' ? second : undefined;

  useEffect(() => {
    if (!paperPair || !b || !primary || !secondary || (primary.start === secondary.start && primary.end === secondary.end)) {
      return;
    }
    const ctrl = new AbortController();
    alignedLedgers(a.id, b.id, ctrl.signal)
      .then((pair) => {
        if (!ctrl.signal.aborted) {
          setAligned({
            key,
            a: pair.current && ledgerCurve(pair.current),
            b: pair.base && ledgerCurve(pair.base),
            fees:
              pair.current?.fees != null && pair.base?.fees != null
                ? [pair.current.fees, pair.base.fees]
                : undefined,
            notice: pair.notice?.replace('，当前仅展示主实验', '')
          });
        }
      })
      .catch(() => {
        if (!ctrl.signal.aborted) {
          setAligned({ key, notice: '共同区间读取失败' });
        }
      });
    return () => ctrl.abort();
  }, [key, paperPair, a.id, b?.id, primary, secondary]);

  const needsRange = paperPair && primary && secondary && (primary.start !== secondary.start || primary.end !== secondary.end);
  const same = aligned?.key === key ? aligned : undefined;
  let x = needsRange ? same?.a : primary?.curve;
  let y = needsRange ? same?.b : secondary?.curve;
  if (b && x && y) {
    const dates = new Set(y.map((row) => row.at));
    x = x.filter((row) => dates.has(row.at));
    const common = new Set(x.map((row) => row.at));
    y = y.filter((row) => common.has(row.at));
  }
  const usable = !!x && x.length > 1 && x[0].equity > 0 && (!b || (!!y && y.length > 1 && y[0].equity > 0));
  const normalized = usable && x ? withRebasedBenchmark(x) : [];
  const missing = first === null || first === 'error' || second === null || second === 'error';
  let fees = same?.fees;
  if (!needsRange && paperPair && primary?.fees != null && secondary?.fees != null) {
    fees = [primary.fees, secondary.fees];
  }

  return (
    <div className="rw-analysis">
      <section className="rw-panel rw-chart">
        <header>
          <h4>{b ? '共同收盘日收益对照' : '实验收盘收益'}</h4>
          <span className="rw-tag-mono">
            {usable && x ? `${x[0].at} — ${x[x.length - 1].at} · ${x.length} 点` : '收盘账本'}
          </span>
        </header>
        {usable && x ? (
          <ExperimentReturnChart
            points={normalized}
            capital={x[0].equity}
            name={`主实验 #${a.id}`}
            benchmarkLabel={`主实验基准 · ${primary?.benchmark}`}
            base={b && y ? { curve: y, capital: y[0].equity, name: `对照 #${b.id}` } : undefined}
          />
        ) : (
          <p role="status">
            {same?.notice ||
              (missing
                ? '缺少可用的历史收盘记录。'
                : !primary || (b && !secondary) || (needsRange && !same)
                  ? '正在读取收盘账本…'
                  : '共同收盘日不足两个，无法绘制区间对照。')}
            {same?.notice?.includes('失败') && <button onClick={() => retry((n) => n + 1)}>重试</button>}
          </p>
        )}
      </section>
      <div className="rw-side">
        <ParameterDiff a={a} b={b} />
        {usable && x && y && b && <IntervalTable main={x} base={y} fees={fees} />}
      </div>
    </div>
  );
}

export function RecordWorkbench({ mode, records, selected, select, onOpen, onAccount, onFactors, loading, error, retry }: Props) {
  const [filter, setFilter] = useState('');
  const [quickFilter, setQuickFilter] = useState<QuickFilter>('all');
  const [offset, setOffset] = useState<number>();
  const [reference, setReference] = useState<string | null>();
  const [override, setOverride] = useState<'main' | 'base'>('main');

  const isLab = mode === 'experiments';
  const textMatched = records.filter((r) =>
    `${r.name} ${r.alpha?.id ?? '#' + r.id} ${r.status}`.toLowerCase().includes(filter.trim().toLowerCase())
  );
  const initial = isLab ? featured(records.flatMap((r) => (r.paper ? [r.paper] : []))) : undefined;
  const active =
    records.find((r) => r.key === selected) ??
    records.find((r) => initial && r.paper?.id === initial.id) ??
    records[0];

  const pageSize = isLab ? 8 : 12;
  const b = records.find(
    (r) =>
      r.key !== active?.key &&
      (reference === undefined ? active?.paper?.comparisonId != null && r.paper?.id === active.paper.comparisonId : r.key === reference)
  );

  // Only return-based filters need ledgers beyond the current page.
  const byReturn = isLab && quickFilter !== 'all';
  const roughPage = Math.floor(Math.max(0, textMatched.findIndex((r) => r.key === active?.key)) / pageSize);
  const prelimPage = Math.min(offset ?? roughPage, Math.max(0, Math.ceil(textMatched.length / pageSize) - 1));
  const candidates = byReturn ? textMatched : textMatched.slice(prelimPage * pageSize, (prelimPage + 1) * pageSize);
  const requested = [
    ...new Map(
      [...candidates, ...(active ? [active] : []), ...(b && isLab ? [b] : [])].map((r) => [r.key, r])
    ).values()
  ];
  const { results, retry: retryResults } = useRecordResults(requested);

  const filtering = byReturn && candidates.some(r => !r.alpha && results[r.key] === undefined);
  const matching = byReturn
    ? textMatched.filter((r) => {
        const res = results[r.key];
        const data = typeof res === 'object' && res ? res : null;
        if (!data) {
          return false;
        }
        if (quickFilter === 'positive') {
          return (data.net ?? 0) > 0;
        }
        return (data.excess ?? 0) > 0;
      })
    : textMatched;

  const selectedPage = Math.floor(Math.max(0, matching.findIndex((r) => r.key === active?.key)) / pageSize);
  const currentPage = Math.min(offset ?? selectedPage, Math.max(0, Math.ceil(matching.length / pageSize) - 1));
  const visible = matching.slice(currentPage * pageSize, (currentPage + 1) * pageSize);

  useEffect(() => {
    if (!selected && !loading && active) {
      select(active.key);
    }
  }, [selected, loading, active?.key, select]);

  function pick(r: ResearchRecord) {
    if (isLab && override === 'base' && r.key !== active?.key) {
      setReference(r.key);
    } else {
      select(r.key);
      setReference(undefined);
      if (isLab) {
        setOverride('base');
      }
    }
  }

  const activeResult = active ? results[active.key] : undefined;
  const activeData = typeof activeResult === 'object' && activeResult ? activeResult : null;

  return (
    <div className={`rw-desk rw-${mode}`}>
      <section className="rw-panel rw-records">
        <header>
          <div className="rw-records-title">
            <h4>{isLab ? '回测成绩表' : '策略版本'}</h4>
            <span className="rw-count-pill">{filtering ? '筛选中…' : matching.length + ' 条'}</span>
          </div>
          <div className="rw-tools">
            {isLab && (
              <div className="rw-quick-filters" aria-label="快速筛选">
                <button type="button" aria-pressed={quickFilter === 'all'} onClick={() => { setQuickFilter('all'); setOffset(0); }}>全部</button>
                <button type="button" aria-pressed={quickFilter === 'positive'} onClick={() => { setQuickFilter('positive'); setOffset(0); }}>正收益</button>
                <button type="button" aria-pressed={quickFilter === 'beat'} onClick={() => { setQuickFilter('beat'); setOffset(0); }}>跑赢基准</button>
              </div>
            )}
            {isLab && (
              <div className="rw-switch" aria-label="点击行设置">
                <button type="button" className="is-main" aria-pressed={override === 'main'} onClick={() => setOverride('main')}>选主实验</button>
                <button type="button" className="is-base" aria-pressed={override === 'base'} onClick={() => setOverride('base')}>选对照</button>
              </div>
            )}
            <input
              aria-label="筛选研究记录"
              placeholder="搜索名称、编号、状态"
              value={filter}
              onChange={(e) => {
                setFilter(e.target.value);
                setOffset(0);
              }}
            />
          </div>
        </header>
        {error && (
          <p role="alert">
            {error} <button onClick={retry}>重新读取</button>
          </p>
        )}
        <div className="rw-scroll">
          <table>
            <thead>
              <tr>
                <th>策略 / 版本</th>
                <th>调仓</th>
                <th>组合配置</th>
                <th>扣费收益</th>
                {isLab ? (
                  <>
                    <th>相对基准¹</th>
                    <th>最大回撤</th>
                    <th>费用 / 元</th>
                    <th>样本区间</th>
                  </>
                ) : (
                  <>
                    <th>模拟收益</th>
                    <th>账户状态</th>
                  </>
                )}
              </tr>
            </thead>
            <tbody>
              {visible.map((r) => {
                const result = results[r.key];
                const data = typeof result === 'object' ? result : null;
                const settings = recordSettings(r);
                const allocation = [
                  settings['资金分配'],
                  settings['持股上限'] && settings['持股上限'] !== '—' ? `至多 ${settings['持股上限']} 只` : ''
                ]
                  .filter(Boolean)
                  .join(' · ');
                const sim = r.paper?.book && r.paper.spec.capital > 0 ? r.paper.book.equity / r.paper.spec.capital - 1 : null;
                const pickState = r.key === active?.key ? 'main' : isLab && r.key === b?.key ? 'base' : undefined;
                return (
                  <tr key={r.key} data-pick={pickState} onClick={() => pick(r)}>
                    <th>
                      <button
                        aria-pressed={Boolean(pickState)}
                        onClick={(e) => {
                          e.stopPropagation();
                          pick(r);
                        }}
                      >
                        {pickState && (
                          <i className={`rw-pick-badge is-${pickState}`} aria-hidden="true">
                            {pickState === 'main' ? '主' : '对'}
                          </i>
                        )}
                        <small>{r.alpha ? r.alpha.id : <>{r.daily ? '日频 ' : ''}#{r.id}</>}</small>
                        <span>{r.name}</span>
                      </button>
                    </th>
                    <td>{settings['调仓'] ?? '盘中'}</td>
                    <td>{allocation || '—'}</td>
                    <td>
                      <ResultValue
                        pill={isLab}
                        value={r.alpha?.history.find((h) => h.phase === '检验' && h.capital === 10000)?.net ?? data?.net}
                      />
                    </td>
                    {isLab ? (
                      <>
                        <td title={data?.benchmark}>
                          <ResultValue value={data?.excess} />
                        </td>
                        <td>{pct(data?.drawdown == null ? null : -data.drawdown)}</td>
                        <td>{amount(data?.fees ?? null)}</td>
                        <td className="rw-sample-cell">
                          {data
                            ? `${data.start.slice(2)} → ${data.end.slice(2)}`
                            : result === 'error'
                              ? '读取失败'
                              : result === undefined
                                ? '读取中'
                                : r.daily?.status && r.daily.status !== 'SUCCEEDED'
                                  ? r.status
                                  : '收盘样本不足'}
                        </td>
                      </>
                    ) : (
                      <>
                        <td>
                          {r.alpha?.accounts.length ? (
                            <a href={liveUrl(r.alpha.accounts[0])} onClick={(e) => e.stopPropagation()}>
                              查看账户 ↗
                            </a>
                          ) : (
                            <ResultValue value={sim} />
                          )}
                        </td>
                        <td>
                          <Stamp value={r.status} />
                        </td>
                      </>
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {!visible.length && !filtering && (
          <p>{loading ? '正在读取版本…' : filter || quickFilter !== 'all' ? '没有匹配的研究记录。' : '暂无研究记录。'}</p>
        )}
        <footer>
          <span>
            {isLab ? '¹ 盘中回测对沪深300，日频回测对股票池等权。区间按各行样本。' : '历史收益按收盘区间，模拟收益自账户启动累计。'}
          </span>
          {requested.some((r) => results[r.key] === 'error') && <button onClick={retryResults}>重读失败项</button>}
          {matching.length > pageSize && (
            <div>
              <button disabled={!currentPage} onClick={() => setOffset(currentPage - 1)} aria-label="上一页">‹</button>
              {currentPage + 1} / {Math.ceil(matching.length / pageSize)}
              <button disabled={(currentPage + 1) * pageSize >= matching.length} onClick={() => setOffset(currentPage + 1)} aria-label="下一页">›</button>
            </div>
          )}
        </footer>
      </section>

      {active &&
        (!isLab ? (
          active.alpha ? (
            <AlphaRuleDetail version={active.alpha} />
          ) : (
            <RuleDetail record={active} result={results[active.key]} onOpen={onOpen} onAccount={onAccount} onFactors={onFactors} />
          )
        ) : (
          <>
            <div className="rw-spotlight">
              <div className="rw-context">
                <div className="rw-context-chips">
                  <b className="rw-chip is-main">
                    <i aria-hidden="true" />
                    主实验 #{active.id}　{active.name}
                  </b>
                  {b && (
                    <span className="rw-chip is-base">
                      <i aria-hidden="true" />
                      对照 #{b.id}　{b.name}
                      <button type="button" onClick={() => setReference(null)} aria-label="移除对照">×</button>
                    </span>
                  )}
                </div>
                <div className="rw-actions">
                  <button type="button" className="is-primary" onClick={() => onOpen(active)}>回测详情 ↗</button>
                  {active.paper?.started && (
                    <button type="button" onClick={() => onAccount(active.id)}>模拟账户 #{active.id} ↗</button>
                  )}
                </div>
              </div>

              {activeData && (
                <div className="rw-spotlight-kpis" aria-label="主实验关键指标">
                  <div>
                    <span>主实验扣费收益</span>
                    <strong><ResultValue value={activeData.net} /></strong>
                    <small>{activeData.start} → {activeData.end}</small>
                  </div>
                  <div>
                    <span>相对基准超额</span>
                    <strong><ResultValue value={activeData.excess} /></strong>
                    <small>{activeData.benchmark || '基准对照'}</small>
                  </div>
                  <div>
                    <span>历史最大回撤</span>
                    <strong>{pct(activeData.drawdown == null ? null : -activeData.drawdown)}</strong>
                    <small>收盘净值口径</small>
                  </div>
                  <div>
                    <span>累计交易费用</span>
                    <strong>{amount(activeData.fees ?? null)} 元</strong>
                    <small>{active.daily ? '日频回测' : '盘中回测'}</small>
                  </div>
                </div>
              )}
            </div>
            <Comparison a={active} b={b} results={results} />
          </>
        ))}
    </div>
  );
}
