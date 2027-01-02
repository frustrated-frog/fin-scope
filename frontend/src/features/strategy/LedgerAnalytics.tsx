import { type ReactNode, useMemo, useState } from 'react';
import {
  type CloseInterval,
  calendarReturns,
  closeIntervals,
  deepestRange,
  realizedHoldingDays,
  windowMetrics,
} from './terminalPerformance';
import { TerminalSeries } from './TerminalSeries';
import { pct } from './deskPerformance';
import type { ReadyLedger } from './PerformanceLedger';
import type { ClassicTrade } from './ClassicStrategies';
import './QuantTerminal.css';

export function LedgerAnalytics({
  report: r,
  selected,
  pick,
  range,
  trades,
  chart,
  inspector,
}: {
  chart: ReactNode;
  inspector: ReactNode;
  report: ReadyLedger;
  selected: string;
  pick: (day: string) => void;
  range: (start: string, end: string) => void;
  trades?: ClassicTrade[];
}) {
  const rows = useMemo(() => closeIntervals(r), [r]);
  const stats = windowMetrics(rows);
  const fills = trades?.filter(
    (t) =>
      t.action === '成交' &&
      t.at.slice(0, 19) > r.start + 'T15:00:00' &&
      t.at.slice(0, 19) <= r.end + 'T15:00:00'
  );
  const turnover =
    fills && fills.every((t) => t.price != null && t.quantity != null) && r.rows.every((d) => d.daily)
      ? fills.reduce((s, t) => s + t.price! * t.quantity!, 0) /
        (r.rows.reduce((s, d) => s + d.closing, 0) / rows.length)
      : null;
  const age = trades ? realizedHoldingDays(trades, r.start, r.end) : undefined;
  return (
    <section className="qt-analytics" aria-label="区间分析">
      <dl className="qt-metrics">
        {[
          ['累计收益', pct(r.net / r.opening)],
          ['超额收益', pct(r.gap == null ? null : r.gap / r.opening)],
          ['年化收益', pct(stats.annual)],
          ['年化波动', pct(stats.vol).replace(/^\+/, '')],
          ['最大回撤', pct(-r.maxDrawdown)],
          ['Sharpe', stats.sharpe?.toFixed(2) ?? '—'],
          ['信息比率', stats.ir?.toFixed(2) ?? '—'],
          ['双边换手', pct(turnover).replace(/^\+/, '')],
        ].map(([label, v]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd
              data-direction={
                ['累计收益', '超额收益', '年化收益', '信息比率', 'Sharpe'].includes(label)
                  ? Math.sign(parseFloat(v)) || undefined
                  : undefined
              }
            >
              {v}
            </dd>
          </div>
        ))}
      </dl>
      {age && (
        <small className="qt-caption">
          已平仓股数加权持有 {age.average == null ? '—' : age.average.toFixed(1) + ' 个自然日'} · 可追溯{' '}
          {age.traced} / {age.sales} 笔卖出 · 按归档成交先进先出
        </small>
      )}
      <PerformanceWindows
        rows={rows}
        selected={selected}
        pick={pick}
        range={range}
        chart={chart}
        inspector={inspector}
      />
    </section>
  );
}

export function PerformanceWindows({
  rows,
  selected,
  pick,
  range,
  chart,
  inspector,
}: {
  rows: CloseInterval[];
  selected: string;
  pick: (day: string) => void;
  range: (start: string, end: string) => void;
  chart: ReactNode;
  inspector: ReactNode;
}) {
  const [metric, setMetric] = useState<'vol' | 'beta' | 'sharpe'>('vol');
  const window = metric === 'sharpe' ? 60 : 20;
  const values = useMemo(
    () =>
      rows.map((_, i) => {
        const block = rows.slice(Math.max(0, i + 1 - window), i + 1);
        return block.length === window && block.every((v) => v.daily) ? windowMetrics(block)[metric] : null;
      }),
    [rows, metric, window]
  );
  const stats = windowMetrics(rows),
    months = calendarReturns(rows, 7),
    years = calendarReturns(rows, 4),
    dd = deepestRange(rows);
  const benchmarkYears = calendarReturns(
    rows.map((r) => ({ ...r, opening: r.marketOpening ?? NaN, closing: r.marketClosing ?? NaN })),
    4
  );
  const duration = dd.depth > 0 ? Math.round((Date.parse(dd.end) - Date.parse(dd.start)) / 86400000) : 0;
  const metricName = { vol: '年化波动', beta: 'Beta', sharpe: 'Sharpe' }[metric];
  return (
    <>
      <div className="qt-split">
        {chart}
        <section className="qt-pane">
          <header>
            <h5>月度收益热力图</h5>
            <small>区间内已观测收盘</small>
          </header>
          <div className="qt-calendar">
            {years.map((year) => (
              <div key={year.key}>
                <b>{year.key}</b>
                {Array.from({ length: 12 }, (_, i) => {
                  const month = months.find((m) => m.key === year.key + '-' + String(i + 1).padStart(2, '0'));
                  return (
                    <button
                      key={i}
                      disabled={!month || month.value == null}
                      data-sign={Math.sign(month?.value ?? 0)}
                      title={
                        month
                          ? month.start + ' 至 ' + month.end + ' · ' + month.count + ' 段'
                          : '区间内无样本'
                      }
                      aria-label={year.key + '年' + (i + 1) + '月区间'}
                      onClick={() => month && range(month.start, month.end)}
                    >
                      <small>{i + 1}月</small>
                      {month?.value == null ? '—' : (month.value * 100).toFixed(1) + '%'}
                    </button>
                  );
                })}
              </div>
            ))}
          </div>
          <table className="qt-year">
            <thead>
              <tr>
                <th>年度区间</th>
                <th>策略</th>
                <th>基准</th>
                <th>超额</th>
              </tr>
            </thead>
            <tbody>
              {years.map((y) => {
                const market = benchmarkYears.find((b) => b.key === y.key)?.value;
                const value = market != null && Number.isFinite(market) ? market : null;
                return (
                  <tr key={y.key}>
                    <th>{y.key}</th>
                    <td>{pct(y.value)}</td>
                    <td>{pct(value)}</td>
                    <td>{pct(y.value != null && value != null ? y.value - value : null)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <div className="qt-readings">
            <span>
              下行年化波动 <b>{pct(stats.downside)}</b>
            </span>
            <span>
              最差 5% 日收益均值 <b>{pct(stats.tailMean)}</b>
            </span>
          </div>
          {dd.depth > 0 && (
            <button className="qt-range-action" onClick={() => range(dd.start, dd.end)}>
              查看最大回撤区间（{duration} 天）　{dd.start} → {dd.end} ↗
            </button>
          )}
        </section>
      </div>
      <div className="qt-split qt-support">
        <section className="qt-pane">
          <header>
            <h5>滚动绩效</h5>
            <label>
              {window} 个连续日收益{' '}
              <select
                aria-label="滚动指标"
                value={metric}
                onChange={(e) => setMetric(e.target.value as typeof metric)}
              >
                <option value="vol">年化波动</option>
                <option value="beta">Beta</option>
                <option value="sharpe">Sharpe</option>
              </select>
            </label>
          </header>
          {values.some((v) => v != null) ? (
            <TerminalSeries
              labels={rows.map((d) => d.end)}
              lines={[{ name: metricName, color: '#77c8f4', values }]}
              title={'滚动' + metricName}
              format={(v) => (metric === 'vol' ? pct(v) : v.toFixed(2))}
              selected={rows.findIndex((d) => d.end === selected)}
              onPick={(i) => pick(rows[i].end)}
            />
          ) : (
            <p className="pl-rolling-compact">
              <span>当前区间共有 {rows.length} 个连续日收益，滚动{metricName}至少需要 {window} 个连续日收益。</span>
            </p>
          )}
        </section>
        {inspector}
      </div>
      <small className="qt-caption">
        按 252 个交易日年化。波动与信息比率至少取 20 个有效日收益，年化收益与零利率 Sharpe 至少取 60
        个。月份和年份按当前覆盖区间计算。
      </small>
    </>
  );
}
