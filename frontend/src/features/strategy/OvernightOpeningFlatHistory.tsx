import { useState } from 'react';
import type { OpeningFlatHistoryQuota, OpeningRow } from './overnightTailSelectionTypes';

type Pair = OpeningRow & { resolutionProbability: number; flatHistoryProbability: number };
type Filter = 'changed' | 'swapped' | 'all';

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
  if (row.flatHistoryProbability > .5) {
    return row.actualMove > 0 ? '判涨命中' : '误报';
  }
  return row.actualMove > 0 ? '漏涨' : '未涨命中';
}

function signed(value: number) {
  return value > 0 ? `+${value}` : String(value);
}

function quotaSummary(quota: OpeningFlatHistoryQuota) {
  if (quota.status !== 'READY') {
    return quota.status === 'TIED' ? '名额边界有并列，跳过本档。' : '缺少完整配对或有重复股票，跳过本档。';
  }
  if (!quota.slots) {
    return '原量价没有判涨，未分配名额。';
  }
  const selection = `按原量价锁定 ${quota.slots} 个名额，换股 ${quota.added.length} 只`;
  if (quota.baseMissing === quota.slots && quota.trialMissing === quota.slots) {
    return `${selection} · 暂无有效结算`;
  }
  const range = quota.minGain === quota.maxGain
    ? signed(quota.minGain) : `${signed(quota.minGain)} 至 ${signed(quota.maxGain)}`;
  return `${selection} · 确认上涨 ${quota.baseUp} → ${quota.trialUp} 只`
    + ` · 未计分 ${quota.baseMissing} → ${quota.trialMissing} 只 · 上涨只数差 ${range}`;
}

export function OvernightOpeningFlatHistory({ rows, quota, formatMove }: {
  rows: OpeningRow[]; quota?: OpeningFlatHistoryQuota; formatMove: (change: number) => string;
}) {
  const [filter, setFilter] = useState<Filter>('changed');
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
  const ready = quota?.status === 'READY' ? quota : null;
  const swaps = pairs.filter(r => ready?.added.includes(r.code) || ready?.removed.includes(r.code));
  const active = (filter === 'changed' && !changes.length) || (filter === 'swapped' && !swaps.length) ? 'all' : filter;
  const visible = active === 'changed' ? changes : active === 'swapped' ? swaps : pairs;
  return <details className="on-check-more on-check-actions">
    <summary>个股平盘修正 · 试验
      <span>改判 {changes.length} / {pairs.length} 只{unscored > 0 && `（${unscored} 只未计分）`}
        {settled.length
          ? ` · 量价命中 ${before} / ${settled.length} → 修正后 ${after} / ${settled.length} · 避免误报 ${avoided} · 新增漏涨 ${missed}`
          : ' · 暂无有效结算'}</span>
    </summary>
    <div className="on-direction-header">
      <div className="on-order" role="group" aria-label="平盘修正范围">
        <button type="button" aria-pressed={active === 'changed'} disabled={!changes.length}
          onClick={() => setFilter('changed')}>只看改判</button>
        {ready && <button type="button" aria-pressed={active === 'swapped'} disabled={!swaps.length}
          onClick={() => setFilter('swapped')}>只看换股</button>}
        <button type="button" aria-pressed={active === 'all'} onClick={() => setFilter('all')}>全部配对</button>
      </div>
      <span>{active === 'swapped'
        ? '换入表示进入固定名额。方向核对仍按概率超过 50% 判涨，主预测与原榜不变。'
        : '过去 20 个交易日同段平盘偏多时下调量价概率。超过 50% 判涨，主预测与原榜不变。'}</span>
    </div>
    {quota && <div className="on-opening-quota">
      <b>同名额核对</b><span>{quotaSummary(quota)}</span>
      {ready && ready.slots > 0 && <span title="共同入选的缺失股票相互抵消。换入和换出股的未知结果决定差值上下限。">
        按修正概率重排，缺结算不补位</span>}
    </div>}
    <div className="on-check-scroll"><table aria-label="个股平盘修正明细"><thead><tr>
      <th>股票</th><th>平盘 / 有效日</th><th>量价概率</th><th>修正后概率</th><th>方向变化</th>
      {ready && ready.slots > 0 && <th>同名额重排</th>}
      <th>后 25 分钟涨跌</th><th>方向核对 · 交易结算</th>
    </tr></thead><tbody>{visible.map(row => <tr key={row.reportId} data-current={changed(row)}>
      <th scope="row"><small>{row.code}</small>{row.name}</th>
      <td>{row.flatHistorySamples != null && row.flatHistoryFlats != null
        ? `${row.flatHistoryFlats} / ${row.flatHistorySamples}` : '缺少记录'}</td>
      <td>{probability(row.resolutionProbability)}</td><td>{probability(row.flatHistoryProbability)}</td>
      <td>{row.flatHistoryReason ? reasons[row.flatHistoryReason] : changed(row) ? '涨 → 未涨' : '方向不变'}</td>
      {ready && ready.slots > 0 && <td>{ready.added.includes(row.code) ? '换入'
        : ready.removed.includes(row.code) ? '换出' : row.resolutionProbability > .5 ? '保留' : '未入选'}</td>}
      <td data-change={row.status === 'SETTLED' ? Math.sign(row.actualMove ?? 0) : 0}>
        {row.status === 'SETTLED' && row.actualMove != null ? formatMove(row.actualMove) : '—'}
      </td>
      <td>{result(row)}{row.verified === false && <sup title="除权待核">＊</sup>}</td>
    </tr>)}</tbody></table></div>
  </details>;
}
