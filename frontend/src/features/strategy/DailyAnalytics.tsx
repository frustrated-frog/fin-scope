import { useEffect, useMemo, useState } from 'react';
import { api } from '../../shared/api/client';
import type { QuantExperiment, QuantStrategySpec, FactorDiagnosticReport } from './quantTypes';
import { PerformanceWindows } from './LedgerAnalytics';
import { TerminalSeries } from './TerminalSeries';
import { FactorEvidenceChart } from './FactorEvidenceChart';
import { amount, pct } from './deskPerformance';
import { windowMetrics } from './terminalPerformance';

export function DailyAnalytics({
  experiment,
  spec,
}: {
  experiment: QuantExperiment;
  spec: QuantStrategySpec | null;
}) {
  const [names, setNames] = useState<Record<string, string>>({});
  useEffect(() => {
    const ctrl = new AbortController();
    api<{ type: string; code: string; name: string }[]>('/api/watchlist/members', { signal: ctrl.signal })
      .then((v) => {
        if (!ctrl.signal.aborted) {
          setNames(Object.fromEntries(v.filter((m) => m.type === 'STOCK').map((m) => [m.code, m.name])));
        }
      })
      .catch(() => {
        /* Older archives may only contain instrument identifiers. */
      });
    return () => ctrl.abort();
  }, []);
  const [selected, setSelected] = useState(''),
    [range, setRange] = useState(['', '']);
  const [factor, setFactor] = useState(''),
    [study, setStudy] = useState<FactorDiagnosticReport[]>([]),
    [error, setError] = useState('');
  useEffect(() => {
    const ctrl = new AbortController();
    if (experiment.datasetId) {
      api<FactorDiagnosticReport[]>('/api/factor-research/diagnostics?datasetId=' + experiment.datasetId, {
        signal: ctrl.signal,
      })
        .then((v) => {
          if (!ctrl.signal.aborted) {
            setStudy(
              v.filter(
                (r) =>
                  r.analysis.datasetFingerprint === experiment.datasetFingerprint &&
                  r.analysis.datasetId === experiment.datasetId
              )
            );
          }
        })
        .catch((e) => {
          if (!ctrl.signal.aborted) {
            setError(e.message || '因子档案读取失败');
          }
        });
    }
    return () => ctrl.abort();
  }, [experiment.datasetId, experiment.datasetFingerprint]);
  const result = experiment.result!;
  const curve = useMemo(
    () =>
      result.equityCurve.filter(
        (d) => (!range[0] || d.tradeDate >= range[0]) && (!range[1] || d.tradeDate <= range[1])
      ),
    [result, range]
  );
  const rows = useMemo(
    () =>
      curve
        .slice(1)
        .map((b, i) => ({
          start: curve[i].tradeDate,
          end: b.tradeDate,
          opening: curve[i].portfolioNav,
          closing: b.portfolioNav,
          marketOpening: curve[i].benchmarkNav,
          marketClosing: b.benchmarkNav,
          daily: true,
        })),
    [curve]
  );
  if (!curve.length) {
    return <p className="qt-empty">日频实验尚无归档净值。</p>;
  }
  const index = Math.max(
      0,
      curve.findIndex((p) => p.tradeDate === selected)
    ),
    cursor = selected && curve[index].tradeDate === selected ? index : curve.length - 1;
  const day = curve[cursor].tradeDate,
    holdings = result.positions.filter((p) => p.tradeDate === day),
    trades = result.trades.filter((t) => t.tradeDate === day);
  const factorKey = spec?.factors.find((f) => f.code === factor)?.code ?? spec?.factors[0]?.code;
  const evidence = study.find((r) => r.analysis.factorCode === factorKey)?.analysis;
  const horizon = evidence?.horizons?.find((h) => h.horizonDays === 1) ?? evidence?.horizons?.[0];
  const dates = curve.map((p) => p.tradeDate),
    first = curve[0],
    last = curve[curve.length - 1];
  const account = last.portfolioNav / first.portfolioNav - 1,
    bench = last.benchmarkNav / first.benchmarkNav - 1;
  const shownName = (code: string) => names[code] || names[code.split('.')[0]] || code;
  let peak = first.portfolioNav;
  const drawdowns = curve.map((p) => {
    peak = Math.max(peak, p.portfolioNav);
    return p.portfolioNav / peak - 1;
  });
  const perf = windowMetrics(rows);
  return (
    <section className="qt-terminal">
      <header className="qt-controls">
        <h4>日频回测分析</h4>
        <small>
          {dates[0]} 至 {last.tradeDate} · 时点股票池等权基准
        </small>
        {range[0] && <button onClick={() => setRange(['', ''])}>全区间</button>}
      </header>
      <dl className="qt-metrics">
        {[
          ['收盘至收盘收益', pct(account)],
          ['等权基准', pct(bench)],
          ['超额收益', pct(account - bench)],
          ['区间回撤', pct(Math.min(...drawdowns))],
          ['年化波动', pct(perf.vol)],
          ['信息比率', perf.ir?.toFixed(2) ?? '—'],
        ].map(([label, v]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd
              data-direction={
                ['收盘至收盘收益', '超额收益', '等权基准'].includes(label)
                  ? Math.sign(parseFloat(v)) || undefined
                  : undefined
              }
            >
              {v}
            </dd>
          </div>
        ))}
      </dl>
      <PerformanceWindows
        rows={rows}
        selected={day}
        pick={setSelected}
        range={(a, b) => setRange([a, b])}
        chart={
          <section className="qt-pane">
            <TerminalSeries
              title="归一化净值"
              labels={dates}
              lines={[
                {
                  name: '策略',
                  color: '#68adff',
                  values: curve.map((p) => p.portfolioNav / first.portfolioNav),
                },
                {
                  name: '等权基准',
                  color: '#a9baca',
                  dashed: true,
                  values: curve.map((p) => p.benchmarkNav / first.benchmarkNav),
                },
              ]}
              selected={cursor}
              onPick={(i) => setSelected(dates[i])}
              format={(v) => v.toFixed(3)}
            />
            <TerminalSeries
              title="区间回撤"
              labels={dates}
              lines={[{ name: '回撤', color: '#c78d9e', values: drawdowns }]}
              selected={cursor}
              onPick={(i) => setSelected(dates[i])}
              format={pct}
            />
          </section>
        }
        inspector={
          <section className="qt-pane">
            <header>
              <h5>{day} 持仓与成交</h5>
              <small>
                {holdings.length} 只持仓 · {trades.length} 笔交易
              </small>
            </header>
            <div className="qt-scroll">
              {holdings.map((p) => (
                <div className="qt-list-row" key={p.instrumentCode}>
                  <b>{shownName(p.instrumentCode)}</b>
                  <span>{p.quantity} 股</span>
                  <span>权重 {pct(p.weight)}</span>
                </div>
              ))}
              {trades.map((t, i) => (
                <div key={i} className="qt-list-row">
                  <b>{shownName(t.instrumentCode)}</b>
                  <span>
                    {t.side === 'BUY' ? '买入' : '卖出'} {t.quantity} 股
                  </span>
                  <span>费用 ¥ {amount(t.fee)}</span>
                </div>
              ))}
              {!holdings.length && !trades.length && <p className="qt-empty">当日没有归档持仓或成交。</p>}
            </div>
          </section>
        }
      />
      {spec?.factors.length ? (
        <section className="qt-pane">
          <header>
            <h5>同数据集的单因子检验</h5>
            <select aria-label="结果因子" value={factorKey} onChange={(e) => setFactor(e.target.value)}>
              {spec.factors.map((f) => (
                <option key={f.code}>{f.code}</option>
              ))}
            </select>
          </header>
          {evidence ? (
            <>
              <div className="qt-readings">
                <span>
                  IC <b>{evidence.icMean.toFixed(3)}</b>
                </span>
                <span>
                  ICIR <b>{evidence.icIr.toFixed(3)}</b>
                </span>
                <span>
                  样本 <b>{evidence.sampleCount}</b>
                </span>
                <small>完整研究样本</small>
              </div>
              {horizon?.groupMeanReturns && (
                <>
                  <small>{horizon.horizonDays} 日持有期</small>
                  <FactorEvidenceChart values={horizon.groupMeanReturns} />
                </>
              )}
            </>
          ) : (
            <p className="qt-empty">{error || '该数据版本尚无已保存的单因子检验。'}</p>
          )}
        </section>
      ) : null}
    </section>
  );
}
