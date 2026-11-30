import { type ReactNode, useEffect, useMemo, useState } from 'react';
import { api } from '../../shared/api/client';
import { KlineChart } from '../watchlist/KlineChart';
import { loadWatchlistMarketHistory, type StockMarketHistory } from '../watchlist/watchlistDailyBarCache';
import { compareStockBenchmark, summarizeStockHistory } from '../watchlist/stockMarketAnalysis';
import { StockFundamentalResearchPanel } from '../watchlist/StockFundamentalResearchPanel';
import type { FundamentalWorkspace } from '../watchlist/fundamentalResearchTypes';
import { TerminalSeries, type TerminalLine } from './TerminalSeries';
import { stockTechnicals } from './stockTechnicals';
import type { PaperVersion } from './PaperLab';
import { StockExecutionEvidence } from './StockExecutionEvidence';
import type { StockDiscoveryMarketContext } from '../../shared/types/marketContext';
import type { StockDiscoveryCandidate, StockDiscoverySector, StockDiscoveryLatest } from './quantTypes';
import './QuantTerminal.css';

interface Member {
  code: string;
  name: string;
  type?: string;
}
function StockChart({
  stock,
  versions,
  forecast,
  experiment,
  picker,
  asOf,
  candidate,
  sectors,
  context,
}: {
  picker: ReactNode;
  asOf: string;
  candidate?: StockDiscoveryCandidate;
  sectors: StockDiscoverySector[];
  context?: StockDiscoveryMarketContext;
  stock: Member;
  versions: PaperVersion[];
  forecast: () => void;
  experiment: (id: number) => void;
}) {
  const [history, setHistory] = useState<StockMarketHistory>(),
    [error, setError] = useState(''),
    [retry, setRetry] = useState(0);
  const [fund, setFund] = useState<FundamentalWorkspace>(),
    [fundError, setFundError] = useState('');
  const [fundOpen, setFundOpen] = useState(false),
    [span, setSpan] = useState(120),
    [date, setDate] = useState(''),
    [indicator, setIndicator] = useState('MACD');
  useEffect(() => {
    let active = true;
    setError('');
    loadWatchlistMarketHistory(stock.code, { force: retry > 0 })
      .then((v) => {
        if (active) {
          setHistory(v);
        }
      })
      .catch((e) => {
        if (active) {
          setError(e.message || '日线读取失败');
        }
      });
    return () => {
      active = false;
    };
  }, [stock.code, retry]);
  useEffect(() => {
    const ctrl = new AbortController();
    api<FundamentalWorkspace>('/api/watchlist/stocks/' + stock.code + '/fundamental-research', {
      signal: ctrl.signal,
    })
      .then((value) => {
        if (!ctrl.signal.aborted) {
          setFund(value);
        }
      })
      .catch((e) => {
        if (!ctrl.signal.aborted) {
          setFundError(e.message || '公司证据读取失败');
        }
      });
    return () => ctrl.abort();
  }, [stock.code]);
  const summary = useMemo(() => summarizeStockHistory(history?.stock.bars), [history]);
  const tech = useMemo(() => stockTechnicals(summary.bars.map((b) => b.close)), [summary]);
  const bars = summary.bars.slice(-span),
    labels = bars.map((b) => b.tradeDate);
  const selected = bars.findIndex((b) => b.tradeDate === date),
    index = selected < 0 ? bars.length - 1 : selected,
    bar = bars[index];
  const comparison = useMemo(
    () => compareStockBenchmark(summary.bars.slice(-span), history?.benchmark?.bars),
    [summary, history, span]
  );
  const lines: TerminalLine[] =
    indicator === 'MACD'
      ? [
          { name: 'DIF · 12/26', color: '#72c4ff', values: tech.dif.slice(-span) },
          { name: 'DEA · 9', color: '#e1ad6d', values: tech.dea.slice(-span) },
        ]
      : indicator === '波动率'
        ? [{ name: '20 日年化波动', color: '#e0ab7b', values: tech.volatility.slice(-span) }]
        : indicator === '动量'
          ? [{ name: '20 日动量', color: '#72cdb8', values: tech.momentum.slice(-span) }]
          : indicator === 'RSI'
            ? [{ name: 'RSI · 14', color: '#bb9aeb', values: tech.rsi.slice(-span) }]
            : [
                { name: '收盘', color: '#d8e3ed', values: bars.map((b) => b.close) },
                {
                  name: '上轨 · 20日',
                  color: '#6dbef0',
                  values: tech.band.slice(-span).map((b) => b?.high ?? null),
                },
                {
                  name: '下轨 · 20日',
                  color: '#83c5ae',
                  values: tech.band.slice(-span).map((b) => b?.low ?? null),
                },
              ];
  const [signal, setSignal] = useState<{ day: string; label: string }>();
  const related = versions.filter((v) => v.spec.codes.includes(stock.code));
  const events = summary.events
    .filter((e) => labels.includes(e.date) && (!bar || e.date <= bar.tradeDate))
    .slice(-5)
    .reverse();
  const missingArchive = fundError.includes('股票标的不存在');
  const articles = (fund?.events ?? [])
    .filter((e) => !bar || (e.publishedAt && e.publishedAt.slice(0, 10) <= bar.tradeDate))
    .slice(0, 5);
  return (
    <div className="qt-stock-content">
      <header className="qt-controls">
        <h4>
          {stock.name} <small>日线研究</small>
        </h4>
        <span>
          {history?.stock.asOf?.slice(0, 10) || labels[labels.length - 1]}　{history?.stock.sourceCode}
        </span>
        <button onClick={forecast}>查看单股预测 ↗</button>
      </header>
      <div className="qt-split qt-instrument">
        <section className="qt-pane">
          <header>
            <h5>价格与成交量</h5>
            <div className="qt-toggle">
              {[20, 60, 120, 250].map((n) => (
                <button key={n} aria-pressed={span === n} onClick={() => setSpan(n)}>
                  {n} 日
                </button>
              ))}
            </div>
          </header>
          {error ? (
            <p role="alert">
              {error} <button onClick={() => setRetry((n) => n + 1)}>重试</button>
            </p>
          ) : !history ? (
            <p role="status">正在读取复权日线…</p>
          ) : (
            <>
              <div className="qt-readings">
                <time>{bar?.tradeDate}</time>
                {[
                  ['开', bar?.open],
                  ['高', bar?.high],
                  ['低', bar?.low],
                  ['收', bar?.close],
                ].map(([l, v]) => (
                  <span key={l}>
                    {l}
                    <b>{typeof v === 'number' ? v.toFixed(2) : '—'}</b>
                  </span>
                ))}
                <span>
                  成交量 <b>{bar?.volume?.toLocaleString('zh-CN') ?? '—'}</b>
                </span>
              </div>
              <KlineChart
                bands={indicator === '布林带' ? tech.band : undefined}
                signal={signal}
                bars={summary.bars}
                visibleBars={span}
                events={summary.events}
                selectedDay={bar?.tradeDate}
                onSelectDay={setDate}
              />
              <div className="qt-legend qt-ma">
                <span>MA 5</span>
                <span>MA 20</span>
                <span>MA 60</span>
                <small>前复权 · 已完成交易日</small>
              </div>
              <header>
                <h5>技术指标</h5>
                <div className="qt-toggle">
                  {['MACD', 'RSI', '布林带', '波动率', '动量'].map((k) => (
                    <button key={k} aria-pressed={indicator === k} onClick={() => setIndicator(k)}>
                      {k}
                    </button>
                  ))}
                </div>
              </header>
              <TerminalSeries
                labels={labels}
                lines={lines}
                selected={index}
                onPick={(i) => setDate(labels[i])}
                title={indicator}
                format={(v) =>
                  indicator === '波动率' || indicator === '动量' ? (v * 100).toFixed(2) + '%' : v.toFixed(2)
                }
              />
              {(history.warnings?.length > 0 || summary.warnings.length > 0) && (
                <details>
                  <summary>行情覆盖与口径</summary>
                  {[...history.warnings, ...summary.warnings].map((v, i) => (
                    <p key={i}>{v}</p>
                  ))}
                </details>
              )}
            </>
          )}
        </section>
        <aside className="qt-stock-side">
          {picker}
          <section className="qt-pane">
            <header>
              <h5>相对沪深300</h5>
              <small>{comparison.sampleCount} 个共同收盘</small>
            </header>
            <div className="qt-readings">
              {[
                ['个股', comparison.stockReturnPct],
                ['基准', comparison.benchmarkReturnPct],
                ['超额', comparison.excessReturnPp],
              ].map(([label, v]) => (
                <span key={label}>
                  {label}{' '}
                  <b>
                    {typeof v === 'number'
                      ? (v > 0 ? '+' : '') + v.toFixed(2) + (label === '超额' ? ' pp' : '%')
                      : '—'}
                  </b>
                </span>
              ))}
            </div>
            <small>
              {comparison.startDate} — {comparison.endDate}　{comparison.reason}
            </small>
          </section>
          <section className="qt-pane">
            <header>
              <h5>量价事件</h5>
              <small>截至 {bar?.tradeDate ?? '—'}</small>
            </header>
            {events.length ? (
              events.map((e) => (
                <button className="qt-list-row" key={e.date + e.code} onClick={() => setDate(e.date)}>
                  <time>{e.date}</time>
                  <b>{e.label}</b>
                  <span>{e.price.toFixed(2)}</span>
                </button>
              ))
            ) : (
              <p className="qt-empty">当前窗口暂无已识别事件。</p>
            )}
          </section>
          <section className="qt-pane">
            <header>
              <h5>公司披露与证据</h5>
              <small>按发布日期</small>
            </header>
            {articles.length ? (
              articles.map((e) => (
                <p className="qt-note" key={e.sampleId}>
                  <time>{e.publishedAt?.slice(0, 10)}　</time>
                  {e.sourceUrl ? (
                    <a href={e.sourceUrl} target="_blank" rel="noreferrer">
                      {e.title}
                    </a>
                  ) : (
                    e.title
                  )}
                </p>
              ))
            ) : (
              <p className="qt-empty">
                {missingArchive ? '该股尚无本地公司研究档案。' : fundError || (fund ? '该日期前暂无已归档披露。' : '正在读取公司证据…')}
              </p>
            )}
            {!missingArchive && <button
              className="qt-range-action"
              onClick={() => setFundOpen(!fundOpen)}
              aria-expanded={fundOpen}
            >
              {fundOpen ? '收起' : '展开'}财务与估值研究
            </button>}
          </section>
          <section className="qt-pane">
            <header>
              <h5>股票池含该股的策略版本</h5>
              <small>{related.length} 个版本</small>
            </header>
            <div className="qt-scroll">
              {related.map((v) => (
                <button className="qt-list-row" key={v.id} onClick={() => experiment(v.id)}>
                  <small>#{v.id}</small>
                  <b>{v.spec.rule.name}</b>
                  <span>↗</span>
                </button>
              ))}
            </div>
            {!related.length && <p className="qt-empty">已归档策略股票池尚未收录该股。</p>}
          </section>
        </aside>
      </div>
      <div className="qt-split qt-support">
        <section className="qt-pane">
          <header>
            <h5>股票发现 · 因子与行业</h5>
            <small>候选快照 {asOf || '—'}</small>
          </header>
          {candidate && asOf <= String(bar?.tradeDate ?? '') ? (
            <>
              <div className="qt-readings">
                <span>
                  候选评分 <b>{candidate.lightweight_score?.toFixed(2) ?? '—'}</b>
                </span>
                <span>
                  排名 <b>{candidate.lightweight_rank ?? '—'}</b>
                </span>
              </div>
              <div className="qt-readings">
                {[
                  ['relative_momentum_20', '20 日相对动量'],
                  ['volatility_20', '20 日波动'],
                  ['amount_ratio_20', '20 日成交额比'],
                  ['trend_consistency', '趋势一致性'],
                ].map(([code, label]) => (
                  <span key={code}>
                    {label}
                    <b>{candidate.factors?.[code]?.toFixed(3) ?? '—'}</b>
                  </span>
                ))}
              </div>
              {sectors
                .filter((g) => candidate.sector_names.includes(g.name))
                .slice(0, 4)
                .map((g) => (
                  <div className="qt-list-row" key={g.code}>
                    <b>{g.name}</b>
                    <span>板块涨跌 {g.change_pct == null ? '—' : g.change_pct.toFixed(2) + '%'}</span>
                    <span>
                      主力净流入{' '}
                      {g.main_net_inflow == null ? '—' : (g.main_net_inflow / 1e8).toFixed(2) + ' 亿元'}
                    </span>
                  </div>
                ))}
            </>
          ) : (
            <p className="qt-empty">所选日期没有可对应的候选因子快照。</p>
          )}
          {context?.businessDate && context.businessDate <= String(bar?.tradeDate ?? '') && (
            <p className="qt-note">
              {context.businessDate} · {context.transitionLabel}　{context.summary}
            </p>
          )}
        </section>
        <StockExecutionEvidence
          stock={stock}
          versions={related}
          day={bar?.tradeDate}
          onInspect={(day, label) => {
            setDate(day);
            setSignal({ day, label });
          }}
        />
      </div>
      {fundOpen && !missingArchive && <StockFundamentalResearchPanel code={stock.code} />}
    </div>
  );
}

export function StockTerminal({
  versions,
  initial,
  onSymbol,
  forecast,
  experiment,
  context,
}: {
  context?: StockDiscoveryMarketContext;
  versions: PaperVersion[];
  initial: string;
  onSymbol: (code: string) => void;
  forecast: (code: string) => void;
  experiment: (id: number) => void;
}) {
  const [pool, setPool] = useState('自选股'),
    [query, setQuery] = useState('');
  const [watch, setWatch] = useState<Member[]>(),
    [candidates, setCandidates] = useState<StockDiscoveryCandidate[]>(),
    [asOf, setAsOf] = useState('');
  const [sectors, setSectors] = useState<StockDiscoverySector[]>([]);
  const [issues, setIssues] = useState<Record<string, string>>({});
  useEffect(() => {
    const c = new AbortController();
    const fail = (kind: string, e: Error) => {
      if (!c.signal.aborted) {
        setIssues((prev) => ({ ...prev, [kind]: e.message }));
      }
    };
    api<Member[]>('/api/watchlist/members', { signal: c.signal })
      .then((v) => {
        if (!c.signal.aborted) {
          setWatch(v.filter((m) => m.type === 'STOCK'));
        }
      })
      .catch((e) => fail('自选股', e));
    api<StockDiscoveryLatest>('/api/quant/stock-discoveries/latest', { signal: c.signal })
      .then((v) => {
        if (!c.signal.aborted) {
          setCandidates('report' in v ? v.report.candidates : []);
          setAsOf('report' in v ? v.report.as_of_date : '');
          setSectors('report' in v ? v.report.sectors : []);
        }
      })
      .catch((e) => fail('发现候选', e));
    return () => c.abort();
  }, []);
  const rows = pool === '自选股' ? watch : candidates;
  const selected =
    [...(watch ?? []), ...(candidates ?? [])].find((m) => m.code === initial) ??
    (!initial ? rows?.[0] : undefined);
  const filtered = rows?.filter((m) => m.name.includes(query) || m.code.includes(query));
  const picker = (
    <section className="qt-pane">
      <header>
        <h5>研究股票池</h5>
        <div className="qt-toggle">
          {['自选股', '发现候选'].map((k) => (
            <button
              key={k}
              aria-pressed={k === pool}
              onClick={() => {
                setPool(k);
                setQuery('');
              }}
            >
              {k}
            </button>
          ))}
        </div>
      </header>
      <div className="qt-stock-search">
        <input
          aria-label="筛选证券"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="股票名称或代码"
        />
        <small>
          {filtered?.length ?? '—'} 只{pool === '发现候选' ? ' · ' + asOf : ''}
        </small>
      </div>
      <div className="qt-scroll qt-tickers">
        {filtered?.map((m) => (
          <button
            className="qt-list-row"
            key={m.code}
            aria-pressed={selected?.code === m.code}
            onClick={() => onSymbol(m.code)}
          >
            <b>{m.name}</b>
            <span>
              {pool === '发现候选' && 'price' in m && typeof m.price === 'number'
                ? '¥ ' + m.price.toFixed(2)
                : ''}
            </span>
          </button>
        ))}
      </div>
      {!filtered?.length && (
        <small>{issues[pool] || (rows ? '当前筛选没有匹配证券。' : '正在读取名单…')}</small>
      )}
    </section>
  );
  return (
    <section className="qt-terminal">
      {selected ? (
        <StockChart
          key={selected.code}
          stock={selected}
          versions={versions}
          picker={picker}
          candidate={candidates?.find((m) => m.code === selected.code)}
          sectors={sectors}
          context={context}
          asOf={asOf}
          forecast={() => forecast(selected.code)}
          experiment={experiment}
        />
      ) : (
        picker
      )}
    </section>
  );
}
