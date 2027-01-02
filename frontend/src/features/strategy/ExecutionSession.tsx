import { AllocationReview } from './AllocationReview';
import { useState } from 'react';
import { amount, pct } from './deskPerformance';
import { PlanReport } from './ExecutionReport';
import { AllocationReadout } from './ClassicStrategies';
import { unsubmitted } from './accountMonitors';
import { ExecutionTape } from './ExecutionTape';
import { TerminalSeries } from './TerminalSeries';
import type { PaperPoint } from './PaperLab';
import './QuantTerminal.css';

function holdingsValue(p: PaperPoint) {
  if (!p.positionValues || !p.holdings || p.cash == null) {
    return null;
  }
  const codes = Object.keys(p.holdings);
  if (
    codes.length !== Object.keys(p.positionValues).length ||
    codes.some((c) => !Number.isFinite(p.positionValues![c]))
  ) {
    return null;
  }
  const value = Object.values(p.positionValues).reduce((s, n) => s + n, 0);
  return Math.abs(p.equity - p.cash - (p.receivable ?? 0) - value) <= 0.011 + 0.005 * codes.length
    ? value
    : null;
}

export function ExecutionSession({
  points,
  day,
  days,
  onDay,
  opening,
  capital,
  name,
  replay,
}: {
  points: PaperPoint[];
  day: string;
  days: string[];
  onDay: (day: string) => void;
  opening?: number;
  capital: number;
  name: (code: string) => string;
  replay: (at: string) => void;
}) {
  const [picked, setPicked] = useState('');
  const [chart, setChart] = useState('权益');
  const [scope, setScope] = useState('整日');
  const index = points.findIndex((p) => p.at === picked),
    i = index < 0 ? points.length - 1 : index,
    point = points[i];
  const values = points.map(holdingsValue),
    labels = points.map((p) => p.at.slice(11, 19));
  let peak = opening ?? points[0]?.equity ?? 0;
  const drawdown = points.map((p) => {
    peak = Math.max(peak, p.equity);
    return peak > 0 ? p.equity / peak - 1 : null;
  });
  const decisionPoint = points.slice(0,i+1).reverse().find(p => p.selection?.ai);
  const latestAI = decisionPoint?.selection;
  const decisionTimes = points.filter(p=>p.selection?.ai?.evidence.alternatives);
  const all = points.flatMap((p) => [...(p.events ?? []).map((e) => ({ ...e, at: p.at })), ...unsubmitted(p)]);
  const lines =
    chart === '权益'
      ? [
          { name: '账户权益', color: '#5eaaff', values: points.map((p) => p.equity) },
          {
            name: '股票池等权基准',
            color: '#a4b6c7',
            dashed: true,
            values: points.map((p) => p.benchmark ?? null),
          },
        ]
      : chart === '仓位'
        ? [
            {
              name: '股票仓位',
              color: '#68c4db',
              values: values.map((v, k) =>
                v == null || !(points[k].equity > 0) ? null : v / points[k].equity
              ),
            },
          ]
        : [{ name: '当日回撤', color: '#cb93a5', values: drawdown }];
  return (
    <section className="qt-terminal qt-session">
      <header className="qt-controls">
        <h4>盘中账户回放</h4>
        <label>
          执行日　
          <select aria-label="执行日" value={day} onChange={(e) => onDay(e.target.value)}>
            {[...new Set([day, ...days])].filter(Boolean).map((d) => (
              <option key={d}>{d}</option>
            ))}
          </select>
        </label>
        <small>{points.length} 个归档时点</small>
      </header>
      {point && (
        <dl className="qt-metrics">
          {[
            ['账户权益（元）', amount(point.equity)],
            ['当日损益（元）', amount(opening == null ? null : point.equity - opening, true)],
            ['累计收益', pct(capital > 0 ? point.equity / capital - 1 : null)],
            ['现金（元）', amount(point.cash ?? null)],
            ['股票市值（元）', amount(values[i])],
            ['总仓位', values[i] == null || point.equity <= 0 ? '—' : ((values[i]! / point.equity) * 100).toFixed(2) + '%'],
          ].map(([label, v]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd
                data-direction={
                  label === '累计收益' || label === '当日损益（元）'
                    ? Math.sign(parseFloat(v.replace(/,/g, ''))) || undefined
                    : undefined
                }
              >
                {v}
              </dd>
            </div>
          ))}
        </dl>
      )}
      {decisionTimes.length > 0 && <div className="qt-controls"><h5>仓位决策复盘</h5>
        <div className="qt-toggle">{decisionTimes.map(p=><button key={p.at} aria-pressed={decisionPoint?.at===p.at}
          onClick={()=>setPicked(p.at)}>{p.at.slice(11,16)}</button>)}</div></div>}
      {decisionPoint && <AllocationReview point={decisionPoint} name={name}/>}
      {point && values[i] == null && (
        <small className="qt-caption">该时点缺少可对平的逐股估值，股票市值与仓位暂缺。</small>
      )}
      <div className="qt-split">
        <section className="qt-pane">
          <header>
            <h5>{day} · 盘中走势</h5>
            <div className="qt-toggle">
              {['权益', '回撤', '仓位'].map((k) => (
                <button key={k} aria-pressed={chart === k} onClick={() => setChart(k)}>
                  {k}
                </button>
              ))}
            </div>
          </header>
          <TerminalSeries
            title={chart === '权益' ? '同额资金走势（元）' : chart}
            labels={labels}
            lines={lines}
            selected={i}
            onPick={(n) => setPicked(points[n].at)}
            format={chart === '权益' ? amount : pct}
          />
          {point && (
            <>
              <div className="qt-readings">
                <time>{labels[i]}</time>
                <span>
                  持股 <b>{point.holdings ? Object.keys(point.holdings).length : '—'}</b>
                </span>
                <span>
                  过期估值 <b>{point.stale?.length ?? '—'}</b>
                </span>
                <span>
                  距上次漏跑 <b>{point.missedBars ?? '—'}</b>
                </span>
              </div>
              <p className="qt-note">
                {point.reason?.replace(/\b\d{6}(?:\.(?:SH|SZ|BJ))?\b/g, (c) => name(c.slice(0, 6)))}
              </p>
              {latestAI && !latestAI.ai?.evidence.alternatives && <AllocationReadout selection={latestAI} name={name}/>}
              {point.selection && !point.selection.ai && !point.selection.skipped && (
                <p className="qt-note">
                  目标权重　
                  {Object.entries(point.selection.targets ?? {})
                    .map(([c, w]) => name(c) + ' ' + pct(w))
                    .join('　') || '空仓'}
                </p>
              )}
              {point.rebalance && <PlanReport plan={point.rebalance} name={name} />}
              <button className="qt-range-action" onClick={() => replay(point.at)}>
                查看时点因子与调仓依据 ↗
              </button>
            </>
          )}
        </section>
        <section className="qt-pane">
          <header>
            <h5>决策与成交</h5>
            <div className="qt-toggle">
              {['整日', '所选时点'].map((k) => (
                <button key={k} aria-pressed={scope === k} onClick={() => setScope(k)}>
                  {k}
                </button>
              ))}
            </div>
          </header>
          <ExecutionTape key={day + scope}
            name={name}
            events={scope === '整日' ? all : all.filter((e) => e.at === point?.at)}
            onInspect={setPicked}
            onReplay={replay}
          />
        </section>
      </div>
    </section>
  );
}
