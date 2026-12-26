import { useState } from 'react';
import { openingProbability } from './overnightOpeningFormat';
import type { OpeningRotation, OpeningRotationRow } from './overnightTailSelectionTypes';

const unscored = { CONFLICT: '两档结算冲突', EX_DATE: '除权剔除', PENDING: '等待十点', MISSING_EXIT: '缺结算' };

function changed(row: OpeningRotationRow) {
  return (row.activityShiftProbability > .5) !== row.rotationSelected;
}

function outcome(row: OpeningRotationRow) {
  if (row.status !== 'SETTLED') {
    return unscored[row.status];
  }
  if (row.actualMove == null) {
    return '缺结算';
  }
  if (changed(row)) {
    return row.rotationSelected
      ? (row.actualMove > 0 ? '补回漏涨' : '新增误报')
      : (row.actualMove > 0 ? '新增漏涨' : '避免误报');
  }
  if (row.rotationSelected) {
    return row.actualMove > 0 ? '判涨命中' : '误报';
  }
  return row.actualMove > 0 ? '漏涨' : '未涨命中';
}

function summary(score: OpeningRotation['comparison']) {
  if (!score.samples) {
    return '暂无有效结算';
  }
  return `判对 ${score.activity.correct} → ${score.trial.correct}，共 ${score.samples} 条有效结算`;
}

function signed(value: number) {
  return value > 0 ? `+${value}` : String(value);
}

export function OvernightOpeningRotation({ rotation, date, formatMove }: {
  rotation?: OpeningRotation; date: string; formatMove: (move: number) => string;
}) {
  const [onlySwaps, setOnlySwaps] = useState(true);
  const day = rotation?.days?.find(item => item.day === date);
  if (!rotation || !day?.rows.length || rotation.comparison.version !== 'opening-activity-quota-v1'
      || day.comparison.version !== rotation.comparison.version) {
    return null;
  }
  const { rows, comparison: score } = day;
  const swaps = rows.filter(changed);
  const filtered = onlySwaps && swaps.length > 0;
  const cutoffs = Array.from(new Set(rows.flatMap(r => r.cutoffs))).sort().join(' + ');
  const methods = [
    ['主预测', score.primary, score.primary.slots],
    ['量价条件修正', score.activity, score.slots],
    ['同名额重排', score.trial, score.slots],
  ] as const;
  const { minCorrectGain, maxCorrectGain, replaced } = score.vsActivity;
  const position = !score.slots ? '没有判涨名额' : score.slots === score.quotes ? '全部判涨'
    : score.unanimousLists ? '基础版同向，沿用量价选择' : score.tied ? '边界并列，沿用量价选择'
      : replaced ? `换股 ${replaced} 次` : '入选股票不变';
  return <details className="on-check-more on-check-actions on-rotation">
    <summary>合并核验 · 同名额重排
      <span>{cutoffs} · 去重后 {score.quotes} 只 · 判涨 {score.slots} 只 · {position} · {summary(score)}</span>
    </summary>
    <div className="on-opening-quota">
      <b>{date} · 往返 {rotation.costBps} 基点</b>
      <span>量价概率超过 50% 才占用名额。09:40 关窗后按流动性重排，缺结算不补位。仅供核验，主预测不变。</span>
    </div>
    {score.samples > 0 && <table aria-label="合并名单当日方向核验"><thead><tr>
      <th>同日同股</th><th>判涨</th><th>判对 / 有效</th><th>命中率</th><th>抓涨</th><th>漏涨</th><th>误报</th><th>判涨后缺结果</th>
    </tr></thead><tbody>{methods.map(([name, counts, calls]) =>
      <tr key={name}><th scope="row">{name}</th><td>{calls}</td><td>{counts.correct} / {score.samples}</td>
        <td>{(100 * counts.correct / score.samples).toFixed(1)}%</td><td>{counts.hits}</td>
        <td>{score.allUp - counts.hits}</td><td>{counts.falseAlarms}</td><td>{counts.missing}</td>
      </tr>)}</tbody></table>}
    <div className="on-direction-header">
      <div className="on-order" role="group" aria-label="合并核验范围">
        <button type="button" aria-pressed={filtered} disabled={!swaps.length}
          onClick={() => setOnlySwaps(true)}>只看换股 {swaps.length}</button>
        <button type="button" aria-pressed={!filtered} onClick={() => setOnlySwaps(false)}>全部 {rows.length}</button>
      </div>
      {score.samples > 0 && <span>全判涨对 {score.allUp} 条 · 全判未涨对 {score.allNonUp} 条
        {minCorrectGain !== maxCorrectGain &&
          ` · 算入换股中未计分的股票，判对条数变化为 ${signed(minCorrectGain)} 至 ${signed(maxCorrectGain)}`}</span>}
    </div>
    <div className="on-check-scroll"><table aria-label="合并名单换股明细"><thead><tr>
      <th>股票</th><th>原榜档位</th><th>主预测</th><th>量价修正</th><th>判涨名额</th><th>后 25 分钟涨跌</th><th>重排后核对</th>
    </tr></thead><tbody>{(filtered ? swaps : rows).map(row => {
      const move = row.status === 'SETTLED' ? row.actualMove : undefined;
      return <tr key={row.code} data-current={changed(row)}>
        <th scope="row"><small>{row.code}</small>{row.name}</th>
        <td>{row.cutoffs.join(' / ')}</td>
        <td>{openingProbability(row.probability)}</td><td>{openingProbability(row.activityShiftProbability)}</td>
        <td className="on-rotation-choice">
          {changed(row) ? row.rotationSelected ? '换入' : '换出' : row.rotationSelected ? '保留' : '未入选'}
        </td>
        <td data-change={Math.sign(move ?? 0)}>{move != null ? formatMove(move) : '—'}</td>
        <td>{outcome(row)}{row.verified === false && <sup title="除权待核">＊</sup>}</td>
      </tr>;
    })}</tbody></table></div>
    {rotation.comparison.days > 1 &&
      <p>同费率累计 {rotation.comparison.days} 个已关窗交易日 · {summary(rotation.comparison)}</p>}
  </details>;
}
