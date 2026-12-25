import { useState } from 'react';
import type { OpeningRow } from './overnightTailSelectionTypes';

type Pair = OpeningRow & { resolutionProbability: number; flatHistoryProbability: number };

const reasons = {
  SHORT_HISTORY: '有效记录不足 10 日',
  CEILING: '已做上限校正',
  OFF_GRID: '价格不在整分网格',
  NO_CALIBRATION: '缺少量价校准',
};
const status = { NO_QUOTE: '缺首根行情', PENDING: '等待十点', MISSING_EXIT: '缺结算', EX_DATE: '除权剔除' };

function probability(value: number) {
  const shown = `${(value * 100).toFixed(2)}%`;
  if (shown === '50.00%' && value !== .5) {
    return (value > .5 ? '>' : '<') + shown;
  }
  return shown;
}

function changed(row: Pair) {
  return row.resolutionProbability > .5 && row.flatHistoryProbability <= .5;
}

function result(row: Pair) {
  if (row.status !== 'SETTLED') {
    return status[row.status];
  }
  if (row.actualMove == null) {
    return '缺结算';
  }
  if (changed(row)) {
    return row.actualMove > 0 ? '新增漏涨' : '避免误报';
  }
  return (row.flatHistoryProbability > .5) === (row.actualMove > 0) ? '命中' : row.actualMove > 0 ? '漏涨' : '误报';
}

export function OvernightOpeningFlatHistory({ rows, formatMove }: {
  rows: OpeningRow[]; formatMove: (change: number) => string;
}) {
  const [showAll, setShowAll] = useState(false);
  const pairs = rows.filter((r): r is Pair => r.resolutionProbability != null && r.flatHistoryProbability != null);
  if (!pairs.length) {
    return null;
  }
  const changes = pairs.filter(changed);
  const settled = pairs.filter((r): r is Pair & { actualMove: number } => r.status === 'SETTLED' && r.actualMove != null);
  const avoided = settled.filter(r => changed(r) && r.actualMove <= 0).length;
  const missed = settled.filter(r => changed(r) && r.actualMove > 0).length;
  const unscored = changes.length - avoided - missed;
  const before = settled.filter(r => (r.resolutionProbability > .5) === (r.actualMove > 0)).length;
  const after = settled.filter(r => (r.flatHistoryProbability > .5) === (r.actualMove > 0)).length;
  const all = showAll || !changes.length;
  return <details className="on-check-more on-check-actions">
    <summary>个股平盘修正 · 试验
      <span>改判 {changes.length} / {pairs.length} 只{unscored > 0 && `（${unscored} 只未计分）`}
        {settled.length
          ? ` · 量价命中 ${before} / ${settled.length} → 修正后 ${after} / ${settled.length} · 避免误报 ${avoided} · 新增漏涨 ${missed}`
          : ' · 暂无有效结算'}</span>
    </summary>
    <div className="on-direction-header">
      <div className="on-order" role="group" aria-label="平盘修正范围">
        <button type="button" aria-pressed={!all} disabled={!changes.length} onClick={() => setShowAll(false)}>只看改判</button>
        <button type="button" aria-pressed={all} onClick={() => setShowAll(true)}>全部配对</button>
      </div>
      <span>过去 20 个交易日同段平盘偏多时下调量价概率。超过 50% 判涨，主预测与排名不变。</span>
    </div>
    <div className="on-check-scroll"><table aria-label="个股平盘修正明细"><thead><tr>
      <th>股票</th><th>平盘 / 有效日</th><th>量价概率</th><th>修正后概率</th><th>方向变化</th>
      <th>实际后 25 分钟</th><th>交易结算核对</th>
    </tr></thead><tbody>{(all ? pairs : changes).map(row => <tr key={row.reportId} data-current={changed(row)}>
      <th scope="row"><small>{row.code}</small>{row.name}</th>
      <td>{row.flatHistorySamples != null && row.flatHistoryFlats != null
        ? `${row.flatHistoryFlats} / ${row.flatHistorySamples}` : '缺少记录'}</td>
      <td>{probability(row.resolutionProbability)}</td><td>{probability(row.flatHistoryProbability)}</td>
      <td>{row.flatHistoryReason ? reasons[row.flatHistoryReason] : changed(row) ? '涨 → 未涨' : '方向不变'}</td>
      <td data-change={row.status === 'SETTLED' ? Math.sign(row.actualMove ?? 0) : 0}>
        {row.status === 'SETTLED' && row.actualMove != null ? formatMove(row.actualMove) : '—'}
      </td>
      <td>{result(row)}{row.verified === false && <sup title="除权待核">＊</sup>}</td>
    </tr>)}</tbody></table></div>
  </details>;
}
