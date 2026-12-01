import { useState } from 'react';
import { Panel, Table } from './DeskStudy';
import { TerminalSeries } from './TerminalSeries';
import type { HorizonStudy } from './FinancialStudyDetails';

const fmt = (v: number | null) => (v == null ? '—' : v.toFixed(3));
const pct = (v: number | null) => (v == null ? '—' : (100 * v).toFixed(2) + '%');
const groupNames = ['低值组', '中间组', '高值组'];
const colors = ['#a794e3', '#edbb67', '#4ac8cf'];
export function FactorDiagnostics({
  study,
  feature,
  horizon,
  ranking,
}: {
  study: HorizonStudy;
  feature: string;
  horizon: number;
  ranking: string;
}) {
  const rows = study.timeline;
  const [cursor, pick] = useState(Math.max(0, rows.map((r) => r.rankIc != null).lastIndexOf(true)));
  const [metric, setMetric] = useState('净值');
  const groups = study.comparisons[ranking]?.[horizon] ?? [];
  const dates = rows.map((r) => r.day);
  return (
    <>
      <div className="fr-grid">
        <Panel title={feature + ' · IC 时间序列'} aside={<small>信号日开盘 → 第 {horizon} 日收盘</small>}>
          <TerminalSeries
            title="因子与后续收益的截面相关"
            labels={dates}
            selected={cursor}
            onPick={pick}
            baseline={0}
            height={155}
            format={fmt}
            lines={[
              { name: 'IC', color: '#59c9dd', values: rows.map((r) => r.ic) },
              { name: 'Rank IC', color: '#c5a2ea', values: rows.map((r) => r.rankIc) },
            ]}
          />
          <footer className="fr-foot">
            <small>同日有效股票 {rows[cursor]?.pairedStocks ?? 0} 只</small>
            <small>{ranking === 'INDUSTRY' ? '按行业内百分位比较' : '按全池因子值比较'}</small>
          </footer>
        </Panel>
        <Panel title="持有期与因子衰减" aside={<small>信号日等权</small>}>
          <Table
            columns={['持有期', '平均 IC', '平均秩 IC', '同期高 − 低', '配对日数']}
            rows={study.decay.map((d) => [
              d.horizon + ' 日',
              fmt(d.ic),
              fmt(d.rankIc),
              pct(d.spread),
              d.spreadDays,
            ])}
          />
          <p className="ds-note">
            逐日计算高低组收益差，再对两组均有完整收益的日期取均值。多日收益窗口可能重叠。
          </p>
        </Panel>
      </div>
      <div className="fr-grid">
        <Panel
          title="分组表现"
          aside={
            <div className="fr-switch">
              {['净值', '目标换手', '高低差'].map((k) => (
                <button key={k} aria-pressed={metric === k} onClick={() => setMetric(k)}>
                  {k}
                </button>
              ))}
            </div>
          }
        >
          <TerminalSeries
            title={
              metric === '净值'
                ? '日内等权样本净值'
                : metric === '目标换手'
                  ? '等权目标变化'
                  : '同期高减低收益'
            }
            labels={dates}
            selected={cursor}
            onPick={pick}
            height={145}
            format={metric === '净值' ? fmt : pct}
            baseline={metric === '净值' ? 1 : 0}
            lines={
              metric === '高低差'
                ? [{ name: horizon + ' 日差值', color: colors[2], values: rows.map((r) => r.spread) }]
                : groupNames.map((name, i) => ({
                    name,
                    color: colors[i],
                    values: rows.map((r) => (metric === '净值' ? r.nav[i] : r.turnover[i])),
                  }))
            }
          />
          <p className="ds-note">
            {metric === '净值'
              ? '各组对具备当日开盘和收盘价的股票等权，连乘单日毛收益，隔夜持有现金。缺失窗口后重新从 1 起算，未计交易成本和成交限制。'
              : metric === '目标换手'
                ? '相邻交易日的组内等权目标比较，取权重绝对变化之和的一半。数值越大，所需调仓越多。'
                : '正值表示高值组同期收益高于低值组。'}
          </p>
        </Panel>
        <Panel title="分组超额收益" aside={<small>持有 {horizon} 日 · 相对所选基准</small>}>
          <Table
            columns={['分组', '平均超额', '有效日数', '股票 × 日期']}
            rows={groups.map((group, i) => [
              groupNames[i],
              pct(group.mean),
              group.days,
              group.n.toLocaleString('zh-CN'),
            ])}
          />
          <p className="ds-note">
            组内对股票等权，再按各自有效日期取平均。比较高低组时可在左图选择「高低差」，查看相同日期的收益差。
          </p>
        </Panel>
      </div>
    </>
  );
}
