import type { MorningPoolDay, MorningPoolReview } from './overnightTailSelectionTypes';
import { MorningPriceSummary } from './OvernightMorningPrices';
import { MorningRankSummary } from './OvernightMorningRank';

export const MORNING_POOL_VERSION = 'overnight-morning-pool-v1';

export function poolProbability(probability: number) {
  const pct = (probability * 100).toFixed(2);
  if (pct === '50.00' && probability !== .5) {
    return probability > .5 ? '略高于 50%' : '略低于 50%';
  }
  return `${pct}%`;
}

function changeLabel(change: MorningPoolDay['changes'][number]) {
  if (change.status !== 'PAIRED') {
    return { MISSING: '缺两段结算', UNCHECKED: '除权待核验', OUTSIDE_ORIGINAL: '未进共同原榜' }[change.status];
  }
  if (change.up == null) {
    return '方向未知';
  }
  const correct = (change.trial > .5) === change.up;
  if (change.up) {
    return correct ? '补回上涨' : '漏掉上涨';
  }
  return correct ? '消除误报' : '新增误报';
}

export function MorningPoolChanges({ record }: { record?: MorningPoolDay }) {
  if (!record) {
    return null;
  }
  const { changes, samples, base, trial } = record;
  if (!changes.length) {
    return <p>两档去重后，当天没有改判。</p>;
  }
  return <details className="on-check-revisions">
    <summary>半小时改判 · 两档去重 {changes.length} 只
      {samples > 0 && ` · 当日命中 ${base.correct} → ${trial.correct} / ${samples}`}</summary>
    <table aria-label="半小时逐股改判">
      <thead><tr><th>股票</th><th>尾盘档</th><th>原概率</th><th>收缩后</th><th>结算</th></tr></thead>
      <tbody>{changes.map(item => <tr key={item.code}>
        <th scope="row">{item.code}</th><td>{item.cutoff}</td><td>{poolProbability(item.base)}</td>
        <td>{poolProbability(item.trial)}</td><td>{changeLabel(item)}</td>
      </tr>)}</tbody>
    </table>
  </details>;
}

export function MorningPoolCheck({ pool, cutoff }: { pool: MorningPoolReview; cutoff: string }) {
  const current = pool.cutoffs[cutoff];
  const dates = pool.history;
  const rows = [{ name: '两档去重', stats: pool }, ...(current ? [{ name: cutoff, stats: current }] : [])];
  return <section className="on-morning-pool">
    <h5>同档收缩 · 前向对照
      <span>{dates.length > 0 && `${dates[0].day} — ${dates[dates.length - 1].day} · `}
        {pool.days} 个有效日 · {pool.samples} / {pool.forecasts} 只次可核验</span></h5>
    {pool.samples > 0 && <table aria-label="半小时同档收缩对照">
      <thead><tr><th>原模型 → 收缩后</th><th>方向命中</th><th>准确率</th><th>抓到上涨</th>
        <th>误报上涨</th><th>全判未涨命中</th><th>概率误差 Brier</th></tr></thead>
      <tbody>{rows.map(({ name, stats }) => {
        const { base, trial, samples, up } = stats;
        return <tr key={name}><th scope="row">{name}</th>{samples ? <>
          <td>{base.correct} → {trial.correct} / {samples}</td>
          <td>{(base.correct * 100 / samples).toFixed(2)}% → {(trial.correct * 100 / samples).toFixed(2)}%</td>
          <td>{up ? `${base.hits} → ${trial.hits} / ${up}` : '无上涨'}</td>
          <td>{base.falseCalls} → {trial.falseCalls}</td><td>{samples - up} / {samples}</td>
          <td>{base.brier?.toFixed(5) ?? '—'} → {trial.brier?.toFixed(5) ?? '—'}</td>
        </> : <td colSpan={6}>尚无有效配对</td>}</tr>;
      })}</tbody>
    </table>}
    <p>每只股票每天取较晚一档，缺结算不回填。{pool.samples > 0
      ? `纠正 ${pool.fixed} 次，改错 ${pool.broken} 次，另有 ${pool.unscoredChanges} 次改判无法计分。`
      : '尚无有效配对。'}
      {pool.gainWithoutBest != null && `去掉改善最大的一天，命中净变化 ${pool.gainWithoutBest > 0 ? '+' : ''}${pool.gainWithoutBest} 次。`}</p>
    <p>原概率占三分之一，同一档全部已发预测的均值占三分之二。少于 6 只时保持原值。只核对新冻结的方向，Brier 按日等权，越低越好。
      {!!pool.missing && `缺同价结算 ${pool.missing} 只次。`}{!!pool.unchecked && `除权待核验 ${pool.unchecked} 只次。`}
      {!!pool.outsideOriginal && `未进共同原榜 ${pool.outsideOriginal} 只次。`}{!!pool.errors && `${pool.errors} 档未通过核验。`}</p>
    <MorningPriceSummary check={pool.priceCheck} />
    <MorningRankSummary rank={pool.pairwise} />
  </section>;
}
