import type { MorningRankReview } from './overnightTailSelectionTypes';
import { changedOutcome, pendingPrice, priceReason } from './morningPriceStatus';

type RankProps = { rank?: MorningRankReview };
const targets = [['price', '全部实价'], ['verifiedPrice', '除权已核'], ['trade', '交易结算']] as const;
const statuses = { SHORT: '名单过短', UNTRAINED: '缺训练系数', TIED: '入选边界并列', RANKED: '排序后名单相同' };

function supported(rank?: MorningRankReview): rank is MorningRankReview {
  return rank?.version === 'overnight-morning-rank-forward-v1' && rank.eligible === false;
}

function signed(n: number) {
  return n > 0 ? `+${n}` : String(n);
}

export function MorningRankSummary({ rank }: RankProps) {
  if (!supported(rank)) {
    return null;
  }
  const settled = targets.some(([key]) => rank.summary[key].samples > 0);
  const pending = rank.history.reduce((n, day) => n + day.changes.filter(r => pendingPrice(r.priceStatus)).length, 0);
  return <details className="on-check-revisions">
    <summary>固定判涨名额 · 14:45 换股核验
      <span>{rank.history.length} 个信号日 · {rank.slots} 个名额 · 换股 {rank.replaced} 次</span>
    </summary>
    {!!rank.invalid && <p>{rank.invalid} 个信号日未通过封存核验，已排除。</p>}
    {settled && <table aria-label="半小时换股对照">
      <thead><tr><th>两档合并</th><th>有效 / 发出</th><th>原模型 → 收缩 → 换股准确率</th>
        <th>抓涨 / 实际上涨</th><th>误报上涨</th><th>净增抓涨范围</th></tr></thead>
      <tbody>{targets.map(([key, label]) => {
        const stats = rank.summary[key];
        const { samples, up, base, pooled, ranked, hitLower, hitUpper, gainBlockInterval95 } = stats;
        const scores = [base, pooled, ranked];
        return <tr key={key}><th scope="row">{label}<small>{stats.days} 个有效日</small></th>
          <td>{samples} / {rank.forecasts}</td>
          {samples ? <>
            <td>{scores.map(s => `${(100 * s.correct / samples).toFixed(2)}%`).join(' → ')}
              {stats.days >= 20 && gainBlockInterval95 && <small>换股相对收缩 95% 区间 {gainBlockInterval95
                .map(v => signed(Number((100 * v).toFixed(2)))).join(' 至 ')} 个百分点</small>}</td>
            <td>{up ? `${scores.map(s => s.hits).join(' → ')} / ${up}` : '无上涨'}</td>
            <td>{scores.map(s => s.errors).join(' → ')}</td>
            <td>{hitLower === hitUpper ? signed(hitLower) : `${signed(hitLower)} 至 ${signed(hitUpper)}`} 次
              {!!(stats.removedMissing + stats.addedMissing) &&
                <small>{key !== 'trade' && pending
                  ? `未知 · 换出 ${stats.removedMissing} · 换入 ${stats.addedMissing}`
                  : `换出缺 ${stats.removedMissing} · 换入缺 ${stats.addedMissing}`}</small>}</td>
          </> : <td colSpan={4}>暂无可核验结果</td>}
        </tr>;
      })}</tbody>
    </table>}
    {!!pending && <p>换入和换出中有 {pending} 只次实价待结算，暂按涨跌未知计算范围。</p>}
    {!settled && !!rank.forecasts && !pending && <p>已封存 {rank.forecasts} 只次，等待次日核验。</p>}
    <p>两档取较晚预测，换股沿用收缩后的判涨数量。净增抓涨相对收缩计算，范围包含换入和换出中所有未知涨跌。
      满 20 个有效日后按连续五日分块估计准确率差的区间。仅作对照，主榜保持原样。</p>
  </details>;
}

export function MorningRankDay({ rank, day }: RankProps & { day: string }) {
  const record = supported(rank) && rank.history.find(row => row.day === day);
  if (!record) {
    return null;
  }
  const { changes, sealedAt, slots, status, modelId, trainingDays, trainedThrough } = record;
  return <details className="on-check-revisions">
    <summary>换入与换出 · {changes.length / 2} 对 · {slots} 个判涨名额</summary>
    <p title={modelId}>{sealedAt.slice(11, 19)} 封存 · 训练 {trainingDays} 日 · 最后结算 {trainedThrough}</p>
    {changes.length ? <table aria-label="半小时逐股换入换出">
      <thead><tr><th>股票 / 档位</th><th>相对收缩</th><th>十点实价</th><th>交易结算</th></tr></thead>
      <tbody>{changes.map(item => <tr key={item.code}>
        <th scope="row">{item.code}<small>{item.cutoff}</small></th>
        <td>{item.ranked ? '换入' : '换出'}</td>
        <td>{changedOutcome(item.ranked, item.price, priceReason(item.priceStatus))}
          {item.price != null && item.verifiedPrice == null && <small>除权待核验</small>}</td>
        <td>{changedOutcome(item.ranked, item.trade, '无有效配对')}</td>
      </tr>)}</tbody>
    </table> : <p>{statuses[status]}，当日没有换股。</p>}
  </details>;
}
