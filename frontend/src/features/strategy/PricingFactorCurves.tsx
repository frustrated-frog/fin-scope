import { useState } from 'react';
import { Panel, Table } from './DeskStudy';
import { TerminalSeries } from './TerminalSeries';
import { compounded, factorColor, percent, type PricingReport } from './pricingTypes';

export function PricingFactorCurves({
  report,
  factor,
  selectFactor,
  day,
  selectDay,
}: {
  report: PricingReport;
  factor: string;
  selectFactor: (k: string) => void;
  day: number;
  selectDay: (i: number) => void;
}) {
  const [single, showSingle] = useState(false);
  const chosen = report.factors.find((f) => f.key === factor) ?? report.factors[0];
  const row = report.rows[day];
  const legs = row?.legs[chosen.key];
  const factors = single ? [chosen] : report.factors;
  return (
    <div className="ap-grid">
      <Panel
        title="定价因子累计收益"
        aside={
          <button aria-pressed={single} onClick={() => showSingle(!single)}>
            {single ? '显示全部因子' : '只看所选因子'}
          </button>
        }
      >
        <TerminalSeries
          title="收盘到收盘 · 因子收益"
          height={190}
          baseline={0}
          labels={report.rows.map((d) => d.day)}
          lines={factors.map((f) => ({
            name: f.name,
            color: factorColor[f.key],
            values: compounded(report.rows.map((d) => d.values[f.key])),
          }))}
          format={percent}
          selected={day}
          onPick={selectDay}
        />
        <p className="ds-note">
          {report.factorVersion && `因子定义 ${report.factorVersion} · `}每日因子收益按复利连接。缺失日留空，下一段重新从零累计。风格收益为两组等权收益之差，未计交易费用。
        </p>
      </Panel>
      <Panel
        title="当日因子分组"
        aside={
          <select aria-label="因子观测日" value={day} onChange={(e) => selectDay(+e.target.value)}>
            {report.rows.map((r, i) => (
              <option key={r.day} value={i}>
                {r.day}
              </option>
            ))}
          </select>
        }
      >
        <div className="ap-switch">
          {report.factors.map((f) => (
            <button key={f.key} aria-pressed={f.key === chosen.key} onClick={() => selectFactor(f.key)}>
              {f.name}
            </button>
          ))}
        </div>
        <div className="ap-readout">
          <span>{chosen.rule}</span>
          <strong style={{ color: factorColor[chosen.key] }}>{percent(row?.values[chosen.key])}</strong>
        </div>
        {chosen.key === 'market' ? (
          <p>市场因子使用所选基准指数的日收益，扣除同日无风险利率。</p>
        ) : legs ? (
          <>
            <Table
              columns={['分组', '有收益 / 入组', '等权收益', '成员举例']}
              rows={[['高分组', legs.high] as const, ['低分组', legs.low] as const].map(([label, leg]) => {
                return [
                  label,
                  leg.n + ' / ' + leg.assigned,
                  percent(leg.mean),
                  leg.examples.join('、') || '—',
                ];
              })}
            />
            <p className="ds-note">
              特征截至 {row.formed} · 名单日期 {row.membership}
              。按特征分三组，取两端。仅有完整收益的成员进入组均值。
            </p>
          </>
        ) : (
          <p className="ds-note">该日缺少可用于事前分组的历史截面。</p>
        )}
        {row?.universeSize != null && <small>历史成员 {row.universeSize.toLocaleString()} 只 · 可计算 20 日动量 {row.momentumCoverage?.toLocaleString() ?? '—'} 只</small>}
        {row?.prior && (
          <small>
            收益区间　{row.prior} 收盘 → {row.day} 收盘
          </small>
        )}
      </Panel>
    </div>
  );
}
