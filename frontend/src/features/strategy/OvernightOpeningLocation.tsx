import { useState } from 'react';
import { openingOutcome, openingProbability } from './overnightOpeningFormat';
import type { OpeningLocation } from './overnightTailSelectionTypes';

type LocationRow = OpeningLocation['days'][number]['rows'][number];

function changed(row: LocationRow) {
  return (row.primary > .5) !== row.locationRise;
}

function formatDelta(value: number) {
  const points = (value * 100).toFixed(2);
  return value > 0 ? '+' + points : points;
}

function Totals({ score }: { score: OpeningLocation['comparison'] }) {
  if (!score.samples) {
    return <p>暂无有效结算，暂不计算准确率。</p>;
  }
  const methods = [
    ['主预测', score.primary],
    ['未加位置', score.withoutLocation],
    ['双位置试验', score.location],
  ] as const;
  const { minCorrectGain, maxCorrectGain, directionInterval95 } = score.location.vsPrimary;
  return <>
    <table aria-label="开盘位置累计核验"><thead><tr>
      <th>同费率累计</th><th>判涨</th><th>判对 / 有效</th><th>准确率</th><th>抓涨</th><th>漏涨</th><th>误报</th><th>判涨后缺结果</th>
    </tr></thead><tbody>{methods.map(([name, count]) => <tr key={name}>
      <th scope="row">{name}</th><td>{count.calls}</td><td>{count.correct} / {score.samples}</td>
      <td>{(100 * count.correct / score.samples).toFixed(1)}%</td><td>{count.hits}</td>
      <td>{score.allUp.correct - count.hits}</td><td>{count.falseAlarms}</td><td>{count.missing}</td>
    </tr>)}</tbody></table>
    <p>全判涨对 {score.allUp.correct} 条 · 全判未涨对 {score.allNonUp.correct} 条
      {minCorrectGain !== maxCorrectGain &&
        ` · 含未计分改判，相对主预测判对条数变化为 ${minCorrectGain} 至 ${maxCorrectGain}`}
      {score.days >= 20 && directionInterval95 &&
        ` · 相对主预测准确率差，五日分块 95% 区间为 ${directionInterval95.map(formatDelta).join(' 至 ')} 个百分点`}</p>
  </>;
}

export function OvernightOpeningLocation({ study, date, formatMove }: {
  study?: OpeningLocation; date: string; formatMove: (move: number) => string;
}) {
  const [verified, setVerified] = useState(false);
  const [changesOnly, setChangesOnly] = useState(true);
  const day = study?.days.find(item => item.day === date);
  if (study?.version !== 'opening-location-forward-v1' || !day?.rows.length
      || day.location.version !== 'opening-location-v1' || study.comparison.version !== day.location.version) {
    return null;
  }
  const { rows, location } = day;
  const changes = rows.filter(changed);
  const filtered = changesOnly && changes.length > 0;
  const settled = rows.filter(row => row.status === 'SETTLED' && row.actualMove != null);
  const correct = (call: (r: LocationRow) => boolean) =>
    settled.filter(r => r.actualMove != null && (r.actualMove > 0) === call(r)).length;
  const checked = study.verified?.version === location.version ? study.verified : null;
  const score = verified && checked ? checked : study.comparison;
  return <details className="on-check-more on-check-actions on-rotation on-location">
    <summary>合并核验 · 开盘位置
      <span>{day.frozenAt.slice(11, 19)} 封存 · 当日 {rows.length} 只 · 改判 {changes.length} 只 · {settled.length
        ? `主预测 → 双位置判对 ${correct(r => r.primary > .5)} → ${correct(r => r.locationRise)} / ${settled.length}`
        : '暂无有效结算'}</span>
    </summary>
    <div className="on-opening-quota">
      <b>{date} · 往返 {study.costBps} 基点</b>
      <span>按 09:35 首根线的开盘价位置和开盘即最低价占比，检验 09:35 至 10:00 方向。仅作对照，不参与排序。</span>
      <span>训练 {location.training} 日{location.training < 60 && '，不足 60 日，沿用未加位置的判断'}</span>
    </div>
    <div className="on-direction-header">
      <div className="on-order" role="group" aria-label="开盘位置累计范围">
        <button type="button" aria-pressed={score === study.comparison} onClick={() => setVerified(false)}>
          全部有效 {study.comparison.samples}</button>
        <button type="button" aria-pressed={score === checked} disabled={!checked} onClick={() => setVerified(true)}>
          除权已核 {checked?.samples ?? 0}</button>
      </div>
      <span>{study.days[study.days.length - 1].day} — {study.days[0].day} · {score.days} 个封存日 · 同日同股只计一次</span>
    </div>
    <Totals score={score} />
    <div className="on-direction-header">
      <div className="on-order" role="group" aria-label="开盘位置当日明细">
        <button type="button" aria-pressed={filtered} disabled={!changes.length}
          onClick={() => setChangesOnly(true)}>当日改判 {changes.length}</button>
        <button type="button" aria-pressed={!filtered} onClick={() => setChangesOnly(false)}>当日全部 {rows.length}</button>
      </div>
      <span>逐股对照主预测 · ＊除权待核</span>
    </div>
    <div className="on-check-scroll"><table aria-label="开盘位置当日明细"><thead><tr>
      <th>股票</th><th>原榜档位</th><th>主预测</th><th>未加位置</th><th>双位置试验</th><th>后 25 分钟涨跌</th><th>核验结果</th>
    </tr></thead><tbody>{(filtered ? changes : rows).map(row => {
      const move = row.status === 'SETTLED' ? row.actualMove : null;
      return <tr key={row.code} data-current={changed(row)}>
        <th scope="row"><small>{row.code}</small>{row.name}</th><td>{row.cutoffs.join(' / ')}</td>
        <td>{openingProbability(row.primary)}</td><td>{row.withoutLocationRise ? '涨' : '未涨'}</td>
        <td className="on-rotation-choice">{row.locationRise ? '涨' : '未涨'}</td>
        <td data-change={Math.sign(move ?? 0)}>{move == null ? '—' : formatMove(move)}</td>
        <td>{openingOutcome(row.status, move, row.primary > .5, row.locationRise)}
          {move != null && !row.verified && <sup title="除权待核">＊</sup>}</td>
      </tr>;
    })}</tbody></table></div>
  </details>;
}
