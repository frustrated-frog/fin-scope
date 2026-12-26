import type { MorningPriceCheck } from './overnightTailSelectionTypes';
import { priceReason } from './morningPriceStatus';

type PriceProps = { check?: MorningPriceCheck };
const sources = { EASTMONEY_5M_RAW: '东方财富', SINA_5M_RAW: '新浪' };

function supported(check?: MorningPriceCheck): check is MorningPriceCheck {
  return check?.version === 'overnight-morning-prices-v1' && check.target === '10:00';
}

function accuracy(correct: number, samples: number) {
  return `${(100 * correct / samples).toFixed(2)}%`;
}

export function MorningPriceSummary({ check }: PriceProps) {
  if (!supported(check)) {
    return null;
  }
  const groups = [['全部实价', check.scores], ['除权已核', check.verifiedScores]] as const;
  const collecting = check.collecting ?? 0;
  return <details className="on-check-revisions">
    <summary>开盘至十点实价 · 两档去重
      <span>{check.days} 个信号日 · 取得 {check.samples} / {check.forecasts} 只次 · 除权已核 {check.verified}</span>
    </summary>
    {check.samples > 0 && <table aria-label="半小时实价方向核验">
      <thead><tr><th>原模型 → 收缩后</th><th>方向命中</th><th>准确率</th>
        <th>抓到上涨</th><th>误报上涨</th><th>全判未涨命中</th></tr></thead>
      <tbody>{groups.map(([label, { base, trial }]) => {
        if (!base?.samples || !trial || trial.samples !== base.samples || trial.up !== base.up) {
          return <tr key={label}><th scope="row">{label}</th><td colSpan={5}>尚无有效配对</td></tr>;
        }
        const { samples, up } = base;
        return <tr key={label}><th scope="row">{label}</th>
          <td>{base.correct} → {trial.correct} / {samples}</td>
          <td>{accuracy(base.correct, samples)} → {accuracy(trial.correct, samples)}</td>
          <td>{up ? `${base.hits} → ${trial.hits} / ${up}` : '无上涨'}</td>
          <td>{base.falseAlarms} → {trial.falseAlarms}</td><td>{samples - up} / {samples}</td>
        </tr>;
      })}</tbody>
    </table>}
    <p>用同一批行情的开盘价和十点价核对，不要求尾盘成交。含一字线 {check.onePrice} 只次，
      缺原交易配对 {check.withoutTradeLabel} 只次，与交易结算方向不同 {check.directionChanges} 只次。</p>
    {!!(check.missing + check.invalid + check.exDates) && <p>未计分 · {collecting > 0 && `采集中 ${collecting} 只次 · `}
      缺同批行情 {check.missing - collecting} · 核验失败 {check.invalid} · 除权日 {check.exDates}</p>}
  </details>;
}

export function MorningPriceDay({ check, day }: PriceProps & { day: string }) {
  if (!supported(check)) {
    return null;
  }
  const rows = check.rows.filter(r => r.day === day);
  if (!rows.length) {
    return null;
  }
  return <details className="on-check-revisions">
    <summary>次日实价 · {rows[0].targetDay} · {rows.filter(r => r.status === 'PRICED').length} / {rows.length} 只</summary>
    <table aria-label="半小时逐股实价">
      <thead><tr><th>股票 / 档位</th><th>原判 → 收缩</th><th>开盘 → 十点 / 元</th><th>实际</th></tr></thead>
      <tbody>{rows.map(row => <tr key={row.code}>
        <th scope="row">{row.code}<small>{row.cutoff}</small></th>
        <td>{row.base > .5 ? '涨' : '未涨'} → {row.trial > .5 ? '涨' : '未涨'}
          {!row.tradeLabel && <small>无交易配对</small>}</td>
        {row.status === 'PRICED' && row.open != null ? <>
          <td>{row.open.toFixed(2)} → {row.end.toFixed(2)}
            <small>{sources[row.source]} {row.frozenAt.slice(11, 19)}</small>
          </td>
          <td data-change={Math.sign(row.end - row.open)}>
            {row.up ? '涨' : row.end === row.open ? '平' : '跌'}
            <small>{row.verified ? '除权已核' : '除权待核'}</small>
            {row.onePrice && <small>含一字线</small>}
            {row.directionChanged && <small>方向不一致</small>}
          </td>
        </> : <td colSpan={2}>{priceReason(row.collecting ? 'COLLECTING' : row.status, '缺开盘价')}</td>}
      </tr>)}</tbody>
    </table>
  </details>;
}
