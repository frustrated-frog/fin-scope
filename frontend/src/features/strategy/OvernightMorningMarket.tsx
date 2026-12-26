import type { MorningMarketReview } from './overnightTailSelectionTypes';
import { poolProbability } from './OvernightMorningPool';
import { changedOutcome, pendingPrice, priceReason } from './morningPriceStatus';

type MarketProps = { market?: MorningMarketReview };
const targets = [['price', '全部实价'], ['vsPool', '实价 · 对照收缩'], ['verifiedPrice', '除权已核'], ['trade', '交易代理']] as const;
const statusText = { APPLIED: '已应用', MISSING_CONTEXT: '缺行情，保留原值', COUNT_LIMIT: '触及数量限制，保留原值' };

function supported(market?: MorningMarketReview): market is MorningMarketReview {
  return market?.version === 'overnight-morning-market-forward-v1' && market.eligible === false;
}

function signed(value: number, digits = 0) {
  const text = value.toFixed(digits);
  return Number(text) > 0 ? `+${text}` : Number(text) === 0 ? '0' : text;
}

function pct(value: number | null) {
  return value == null ? '缺数据' : `${(100 * value).toFixed(2)}%`;
}

function SourceCheck({ market }: { market: MorningMarketReview }) {
  const groups = market.sourceGroups;
  if (!groups || (!groups.mixed && !groups.consistent)) {
    return null;
  }
  const changed = (groups.mixed?.changedDays ?? 0) + (groups.consistent?.changedDays ?? 0);
  return <details className="on-check-revisions">
    <summary>同档行情源核验
      <span>应用 {market.applied} 日 · 出现改判 {changed} 日 · 同档换源 {groups.mixed?.days ?? 0} 日</span>
    </summary>
    <p>仅统计使用市场调整的日期。每档单独对照当日与此前五个交易日，任一档换源都可能改变参与比较的股票。</p>
    <table aria-label="按扫描来源核验实价改判">
      <thead><tr><th>同档来源</th><th>有价日 / 应用日</th><th>未核验 / 改判</th>
        <th>实价判对 / 有效</th><th>判对变化</th><th>抓涨变化</th><th>误报变化</th></tr></thead>
      <tbody>{(['consistent', 'mixed'] as const).map(key => {
        const score = groups[key];
        if (!score) {
          return null;
        }
        return <tr key={key}>
          <th scope="row">{key === 'consistent' ? '来源稳定' : '出现换源'}</th>
          <td>{score.pricedDays} / {score.days}</td>
          <td>{score.unpricedChanges} / {score.changedCalls}
            {!!score.pendingChanges && <small>其中待结算 {score.pendingChanges}</small>}</td>
          {score.samples ? <>
            <td>{score.baseCorrect} → {score.trialCorrect} / {score.samples}</td>
            <td>{signed(score.gain)}</td><td>{signed(score.hitGain)}</td><td>{signed(score.falseCallGain)}</td>
          </> : <td colSpan={4}>暂缺有效实价</td>}
        </tr>;
      })}</tbody>
    </table>
  </details>;
}

function sourceName(source: string | null) {
  if (!source) {
    return '缺行情';
  }
  return source === 'TENCENT_LIVE' ? '腾讯' : source === 'EASTMONEY_LIVE' ? '东方财富' : '来源待核';
}

function changeCounts(market: MorningMarketReview) {
  let corrected = 0;
  let worsened = 0;
  let missing = 0;
  let pending = 0;
  let unavailable = 0;
  let pricedDays = 0;
  for (const day of market.history) {
    const before = corrected + worsened;
    for (const row of day.changes) {
      if (row.price == null) {
        if (pendingPrice(row.priceStatus)) {
          pending += 1;
        } else if (!row.priceStatus || row.priceStatus === 'NO_MARK') {
          missing += 1;
        } else {
          unavailable += 1;
        }
      } else if ((row.market > .5) === row.price) {
        corrected += 1;
      } else {
        worsened += 1;
      }
    }
    if (corrected + worsened > before) {
      pricedDays += 1;
    }
  }
  return { corrected, worsened, missing, pending, unavailable, pricedDays };
}

function DirectionChanges({ price, counts }: {
  price: MorningMarketReview['summary']['price'];
  counts: ReturnType<typeof changeCounts>;
}) {
  const { corrected, worsened, missing, pending, unavailable, pricedDays } = counts;
  if (!price && !pending && !missing && !unavailable) {
    return null;
  }
  const interval = price && price.days >= 20 && price.gainBlockInterval95;
  let evidence = '满 20 个有效日后估计准确率差区间。';
  if (!pricedDays) {
    if (pending || unavailable) {
      evidence = '目前没有可核对的改判，暂无法评估效果。';
    } else {
      evidence = missing ? '发生改判的股票均缺实价，暂无法评估改判。' : '未改变涨跌判断，暂无法评估改判。';
    }
  } else if (interval && interval[0] === interval[1]) {
    evidence = '连续五日分块重抽的区间上下限相同，暂无法据此判断稳定性。';
  } else if (interval) {
    const bounds = interval.map(v => signed(v * 100, 2)).join(' 至 ');
    evidence = `准确率差 95% 区间 ${bounds} 个百分点，按全部有效日连续五日分块估算。`;
  }
  return <>
    <div className="on-market-meta" role="group" aria-label="实价改判核验">
      {price && <span>实价有效 {price.days} 日，其中 {pricedDays} 日可核对改判</span>}
      {price && !!pricedDays && <>
        <span>改对 {corrected} 次</span><span>改错 {worsened} 次</span>
      </>}
      {!!pending && <span>待结算 {pending} 次</span>}
      {!!missing && <span>改判缺价 {missing} 次</span>}
      {!!unavailable && <span>无法核验 {unavailable} 次</span>}
    </div>
    {price && <p>同批实价全判涨 {pct(price.up / price.samples)}，全判不涨 {pct((price.samples - price.up) / price.samples)}。
      {evidence}</p>}
  </>;
}

export function MorningMarketSummary({ market }: MarketProps) {
  if (!supported(market)) {
    return null;
  }
  const { price } = market.summary;
  const counts = changeCounts(market);
  const hasSamples = targets.some(([key]) => market.summary[key]?.samples);
  const dates = market.history;
  return <details className="on-check-revisions on-market-check">
    <summary>市场调整 · 14:45 前向对照
      <span>已应用 {market.applied} / {dates.length} 日
        {price && ` · 实价判对 ${price.baseCorrect} → ${price.trialCorrect} / ${price.samples}`}</span>
    </summary>
    {!!dates.length && <p>{dates[0].day} 至 {dates[dates.length - 1].day} · 缺行情 {market.missingContext} 日，
      触及数量限制 {market.limited} 日。这些日期按原值计入对照。</p>}
    {!!market.invalid && <p>{market.invalid} 日的对照记录未通过核验，已排除。</p>}
    {price ? <div className="on-market-balance" aria-label="实价判对变化">
      <strong>判对变化 {signed(price.gain)} 次</strong>
      <span>抓涨 {signed(price.hitGain)} 次</span><span>误报 {signed(price.falseCallGain)} 次</span>
      <span>{counts.pending || counts.unavailable ? '未核验改判全错时' : '改判缺价全错时'} {signed(price.worst)} 次</span>
      {price.gainWithoutBest != null && <span>去最佳日 {signed(price.gainWithoutBest)} 次</span>}
    </div> : !!market.forecasts && <p>已封存 {market.forecasts} 只次，暂无可核对的次日十点实价。</p>}
    {hasSamples && <table aria-label="市场调整准确率核验">
      <thead><tr><th>对照口径</th><th>有效 / 发出</th><th>对照 → 调整准确率</th>
        <th>判对变化</th><th>抓涨变化</th><th>误报变化</th><th>Brier 变化</th></tr></thead>
      <tbody>{targets.map(([key, name]) => {
        const score = market.summary[key];
        return <tr key={key}><th scope="row">{name}</th>{score?.samples ? <>
          <td>{score.samples} / {market.forecasts}</td>
          <td>{pct(score.baseCorrect / score.samples)} → {pct(score.trialCorrect / score.samples)}</td>
          <td>{signed(score.gain)}</td><td>{signed(score.hitGain)}</td><td>{signed(score.falseCallGain)}</td>
          <td>{signed(score.brierChange, 6)}</td>
        </> : <td colSpan={6}>暂缺有效配对</td>}</tr>;
      })}</tbody>
    </table>}
    <DirectionChanges price={price} counts={counts} />
    <p>同日同股只取较晚档。{hasSamples && '仅第二行与同档收缩比较，其余与原模型比较。Brier 按日等权，越低越好。'}主榜保持原样。</p>
    <SourceCheck market={market} />
  </details>;
}

function gapLabel(key: string) {
  const [day, kind, cut] = key.split('|');
  return `${day.slice(5)} ${kind === 'DAILY' ? '前一交易日日线' : `${cut} 档扫描`}`;
}

export function MorningMarketDay({ market, day }: MarketProps & { day: string }) {
  const entry = supported(market) && market.history.find(record => record.day === day);
  if (!entry) {
    return null;
  }
  const { price, activity, changes, status, gaps } = entry;
  return <details className="on-check-revisions on-market-day">
    <summary>市场调整 · {statusText[status]}{status === 'APPLIED' && ` · 改判 ${changes.length} 只`}</summary>
    <p className="on-market-meta">
      <span>{entry.sealedAt.slice(11, 19)} 封存</span>
      <span>累计判涨差 {signed(entry.difference)} 只次（限 ±18）</span>
      {!!price.samples && <span>实价判对 {price.baseCorrect} → {price.trialCorrect} / {price.samples}</span>}
    </p>
    <p className="on-market-meta">
      <span>前日上涨占比 {pct(entry.breadth)}</span>
    </p>
    <p className="on-market-meta">
      <span>成交额中位数相对此前五日同档的分位</span>
      <span>14:30 档 {pct(activity['14:30'])} · 14:45 档 {pct(activity['14:45'])}</span>
    </p>
    {entry.scanSources && <p className="on-market-meta">
      <span>本日扫描 · 14:30 {sourceName(entry.scanSources['14:30'])} · 14:45 {sourceName(entry.scanSources['14:45'])}</span>
      {!!entry.mixedCutoffs?.length && <span>{entry.mixedCutoffs.join('、')} 档与此前五日相比出现换源</span>}
    </p>}
    {!!gaps.length && <p>缺少可核验的输入 · {gaps.map(gapLabel).join('、')}</p>}
    {!!changes.length && <table aria-label="市场调整逐股改判">
      <thead><tr><th>股票</th><th>原概率 → 调整后</th><th>实价核验</th></tr></thead>
      <tbody>{changes.map(row => <tr key={row.code}>
        <th scope="row">{row.code}<small>{row.cutoff} 档</small></th>
        <td>{poolProbability(row.base)} → {poolProbability(row.market)}</td>
        <td>{changedOutcome(row.market > .5, row.price, priceReason(row.priceStatus, '缺实价'))}</td>
      </tr>)}</tbody>
    </table>}
  </details>;
}
