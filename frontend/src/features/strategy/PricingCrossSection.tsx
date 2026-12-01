import { useState } from 'react';
import { Panel } from './DeskStudy';
import { FactorMatrix } from './FactorMatrix';
import { TerminalSeries } from './TerminalSeries';
import { factorColor, number, percent, type CrossSection, type Factor } from './pricingTypes';

type Props = {
  data: CrossSection; factors: Factor[]; factor: string; selectFactor: (key: string) => void;
  day: number; selectDay: (index: number) => void;
};

export function PricingCrossSection({ data, factors, factor, selectFactor, day, selectDay }: Props) {
  const [sort, setSort] = useState('value');
  const cells = data.sorts[sort];
  const current = data.daily[day];
  const chosen = factors.find((f) => f.key === factor) ?? factors[0];
  const available = data.premia[chosen.key]?.n ?? 0;
  return (
    <div className="ap-grid ap-cross-section">
      <Panel title="横截面风险溢价" aside={<small>Fama–MacBeth · 日频</small>}>
        <table className="pf-source-table">
          <thead><tr>{['风险因子', '日均溢价', '标准误', 't 值', '有效日'].map((s) => <th key={s}>{s}</th>)}</tr></thead>
          <tbody>{factors.map(({ key, name }) => {
            const row = data.premia[key];
            return <tr key={key} data-selected={chosen.key === key}>
              <th scope="row"><button aria-pressed={chosen.key === key} onClick={() => selectFactor(key)}>{name}</button></th>
              <td>{percent(row?.mean)}</td><td>{percent(row?.se)}</td><td>{number(row?.t)}</td><td>{row?.n ?? 0}</td>
            </tr>;
          })}</tbody>
        </table>
        <p className="ds-note">先用此前 {data.window} 个交易日估计个股暴露，再比较当日不同暴露股票的收益。标准误按日序列作 HAC 调整，最多滞后 5 日。</p>
      </Panel>
      <Panel title="控制规模后的风格收益" aside={
        <select aria-label="组内排序因子" value={sort} onChange={(e) => setSort(e.target.value)}>
          {factors.filter((f) => f.key in data.sorts).map((f) => <option key={f.key} value={f.key}>{f.name}</option>)}
        </select>
      }>
        {cells && <FactorMatrix label="市值组" columns={['低分', '中分', '高分', '高 − 低']} rows={['小市值', '中市值', '大市值']}
          values={cells.map((r) => r.map((c) => c.mean))} counts={cells.map((r) => r.map((c) => c.n))} format={percent} />}
        <p className="ds-note">先按市值分三组，再在各组内按风格排序。最后一列对同日高低组作差，再取日均值。每格下方是参与计算的交易日数。</p>
      </Panel>
      <Panel title={chosen.name + '风险溢价走势'} aside={<small>{available} 个有效日 · 当前截面 {current?.n.toLocaleString() ?? '—'} 只股票</small>}>
        <TerminalSeries title="每单位因子暴露的日溢价" labels={data.daily.map((r) => r.day)} baseline={0} height={155}
          selected={day} onPick={selectDay} format={percent} columns
          lines={[{ name: chosen.name, color: factorColor[chosen.key], values: data.daily.map((r) => r.prices?.[chosen.key] ?? null) }]} />
      </Panel>
    </div>
  );
}
