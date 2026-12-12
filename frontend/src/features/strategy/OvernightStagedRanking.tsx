import { useState } from 'react';
import { horizonLabels, percent } from './OvernightHorizons';
import type { ExitHorizon, OvernightAutomationJob } from './overnightTypes';

export function OvernightStagedRanking({ job, target, onSelect }: {
  job: OvernightAutomationJob; target: ExitHorizon; onSelect: (code: string) => void;
}) {
  const [sort, setSort] = useState<'expected' | 'opening' | 'direction'>('expected');
  const staged = job.shadowStudy?.staged;
  const result = staged?.targets[target];
  if (!staged || !result) {
    return <p>该窗口没有冻结分段预测。</p>;
  }
  const opening = staged.targets.OPEN;
  const directions = new Map(staged.direction.rows?.map(row => [row.reportId, row]));
  const rows = result.rows ?? [];
  const rank = sort === 'opening' && target === 'OPEN' ? 'expected' : sort;
  const score = (r: typeof rows[number]) => {
    if (rank === 'direction') {
      const d = directions.get(r.reportId);
      return d && !d.fallback ? d.calibrated : -1;
    }
    return r[rank];
  };
  const ordered = [...rows].sort((a, b) => score(b) - score(a) || a.code.localeCompare(b.code));
  return <>
    <div className="overnight-window-filter" role="group" aria-label="分段排序依据">
      <button type="button" aria-pressed={rank === 'expected'} onClick={() => setSort('expected')}>扣费收益</button>
      {target !== 'OPEN' && <button type="button" aria-pressed={rank === 'opening'} onClick={() => setSort('opening')}>仅按开盘</button>}
      <button type="button" aria-pressed={rank === 'direction'} onClick={() => setSort('direction')}
        disabled={!staged.direction.rows?.some(d => !d.fallback)}>收盘上涨概率</button>
      <span>开盘训练 {opening?.days ?? 0} 日 · 当前时点 {result.days} 日 / {result.samples} 条 · 市场快照覆盖 {staged.marketCount} 只</span>
    </div>
    <p>开盘扣费收益加上开盘后的增量，均相对同一入场价计算。收盘上涨概率单独比较次日收盘和决策参考价，来源不足的股票不参与融合排序。</p>
    {ordered.length ? <table><thead><tr><th>排名 / 股票</th><th>开盘扣费</th>
      {target !== 'OPEN' && <th>开盘后增量</th>}<th>{horizonLabels[target]} 预计扣费收益</th><th>次日收盘上涨概率 · 融合</th>
    </tr></thead><tbody>{ordered.map((row, i) => {
      const d = directions.get(row.reportId);
      return <tr key={row.reportId}><th><button type="button" onClick={() => onSelect(row.code)}>
        {rank === 'direction' && score(row) < 0 ? '—' : i + 1}　{job.candidates?.find(c => c.instrumentCode === row.code)?.instrumentName ?? row.code}
      </button><small>{row.code}</small></th><td data-change={Math.sign(row.opening)}>{percent(row.opening)}</td>
        {target !== 'OPEN' && <td data-change={Math.sign(row.increment)}>{percent(row.increment)}</td>}
        <td data-change={Math.sign(row.expected)}>{percent(row.expected)}</td>
        <td>{!d ? '未达到样本要求' : d.fallback ? '不足两项，沿用原值' : `${(d.calibrated * 100).toFixed(1)}% · ${d.sources.length} 项`}</td>
      </tr>;
    })}</tbody></table> : <p>分段样本不足或收益无区分度。至少需要 {result.minimumDays} 个有效日，每日 6 条，当前至少 3 只。</p>}
  </>;
}
