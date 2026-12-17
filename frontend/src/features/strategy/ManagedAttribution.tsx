import { useState } from 'react';
import type { StageReport } from './StageAttribution';

type Parts = { onlyStrategy: number; onlyControl: number; shared: number; net: number };
export type PairedAttribution = { reason: string } | (Parts & {
  pnlAttribution?: StageReport;
  start: string; end: string; days: number; feeEffect: number; receivable: number; residual: number;
  exposureEffect?: number | null; remaining: number; other: number;
  stocks: (Parts & { code: string; name?: string | null; days: number })[];
});

const money = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2, signDisplay: 'exceptZero' });

function amount(value: number) {
  return <span className={value > 0 ? 'positive' : value < 0 ? 'negative' : undefined}>
    {money.format(value)}
  </span>;
}

function Bar({ value, max }: { value: number; max: number }) {
  return <div className="al-gap" aria-hidden="true">
    <i style={{ width: Math.abs(value) / max * 50 + '%', [value < 0 ? 'right' : 'left']: '50%',
      backgroundColor: value < 0 ? 'var(--st-down)' : 'var(--st-up)' }} />
  </div>;
}

export function ManagedAttribution({ job, name, history, forward, phase, unresolved }: {
  job: number; name: string; history?: PairedAttribution; forward?: PairedAttribution;
  phase: string; unresolved: number;
}) {
  const [paper, setPaper] = useState(false);
  const data = paper ? forward : history;
  const report = data && !('reason' in data) ? data : null;
  const buckets = report ? [
    ['主策略独有', report.onlyStrategy], ['对照独有（反向）', report.onlyControl], ['共同持仓差', report.shared],
    ['应收变化差', report.receivable], ['未解释差额', report.residual],
  ] as const : [];
  const max = Math.max(0.01, ...buckets.map(([, value]) => Math.abs(value)));
  const stockMax = Math.max(0.01, ...report?.stocks.map(row => Math.abs(row.net)) ?? []);
  return <section className="al-contribution" aria-label="持仓收益差归因">
    <div className="al-contribution-title">
      <strong>收益差归因 · #{job} {name}</strong>
      {report && <small>{report.start} 至 {report.end} · {report.days} 日 · 主策略减对照 / 元</small>}
      {forward ? <div>
        <button aria-pressed={!paper} onClick={() => setPaper(false)}>{phase}回测</button>
        <button aria-pressed={paper} onClick={() => setPaper(true)}>配对模拟</button>
      </div> : <small>{phase}回测</small>}
    </div>
    {report ? <>
      <div className="al-contribution-grid">
        <div className="al-breakdown">
          <div><b>扣费后差额</b><strong>{amount(report.net)}</strong></div>
          {buckets.map(([label, value]) => <div key={label}>
            <span>{label}</span><Bar value={value} max={max} /><b>{amount(value)}</b>
          </div>)}
          <small>已计入税费差 {amount(report.feeEffect)} 元</small>
          {report.exposureEffect != null && <small title="前收盘股票市值差乘沪深 300 当日涨幅，逐日求和">
            仓位差按沪深 300 折算 {amount(report.exposureEffect)} 元 · 仅作参照
          </small>}
        </div>
        <div className="al-scroll">
          <table aria-label="个股对收益差的贡献">
            <thead><tr>{['证券', '涉及天数', '主策略独有', '对照独有（反向）', '共同持仓差', '净贡献 / 元'].map(label =>
              <th key={label}>{label}</th>)}</tr></thead>
            <tbody>
              {report.stocks.map(row => <tr key={row.code}>
                <td>{row.name || row.code} {row.name && <span className="al-code">{row.code}</span>}</td>
                <td>{row.days}</td><td>{amount(row.onlyStrategy)}</td><td>{amount(row.onlyControl)}</td>
                <td>{amount(row.shared)}</td><td><div className="al-impact">
                  <Bar max={stockMax} value={row.net} /><b>{amount(row.net)}</b>
                </div></td>
              </tr>)}
              {report.remaining > 0 && <tr><td colSpan={5}>其余 {report.remaining} 只合计</td><td>{amount(report.other)}</td></tr>}
              {!report.stocks.length && <tr><td colSpan={6}>该区间两组均无持仓或成交。</td></tr>}
            </tbody>
          </table>
        </div>
      </div>
      <p>按日归类，含买入和卖出日。对照独有股票盈利时，主策略相对少赚，贡献记负。
        {!paper && unresolved > 0 && <span> 两组共 {unresolved} 个持仓股日的公司行为待核验。</span>}
      </p>
    </> : <p role="status">{data && 'reason' in data ? data.reason : '该阶段尚无可逐日拆分的成交与收盘记录。'}</p>}
  </section>;
}
