import { percent } from './OvernightHorizons';
import type { RankBenchmark } from './overnightTailSelectionTypes';

const methods: Record<string, string> = {
  pool: '全部共同候选', original: '原分时榜', selected: '联合排序', v2: 'V2 净收益排序',
  expected: '仅回归收益', profit: '仅盈利概率', distribution: '原分布期望', adjusted: '原分布风险调整',
  direction: '收盘上涨概率', factors: '量化因子对照', risk: '涨跌风险对照', staged: '分段收益',
  environment: '市场与行业', continuation: '量价延续', path: '尾盘变化',
  JOINT: '分时 · 联合分时', DAILY_MINUTE: '分时 · 日线＋分钟',
};

const rate = (value: number) => `${(value * 100).toFixed(1)}%`;

function BestOfMany({ result }: { result: NonNullable<RankBenchmark['bestOfMany']> }) {
  const count = result.draws.toLocaleString('zh-CN');
  const repeats = result.atLeast.toLocaleString('zh-CN');
  return <div className="on-chance">
    <p>{result.methods} 种排序产生 {result.distinct} 组不同的前三组合。实际最高盈利比例 <b>{rate(result.observed)}</b>。
      同时看这些方法，随机重排中至少一榜达到或超过这个水平的比例为 <b>{rate(result.atLeast / result.draws)}</b>。</p>
    <p>固定每日盈利只数、榜单重合和并列权重，在当天股票间重排盈利标记。
      {result.exact ? `遍历全部 ${count} 种分配` : `模拟 ${count} 次`}，其中 {repeats} 次达到该水平。只用于判断多榜择优的偶然性。</p>
  </div>;
}

export function OvernightRankBenchmark({ data, fixedSources = false }: { data: RankBenchmark; fixedSources?: boolean }) {
  const { dates, windows, random } = data;
  const pool = data.methods.find(r => r.method === 'pool');
  const entries = data.methods.filter(r => r !== pool);
  return <details className="on-check-more on-benchmark">
    <summary>{fixedSources ? '固定分时来源复核' : `同日排序横评 · ${entries.length} 种方法`} · 完整结算 {dates.length} / {windows} 日</summary>
    {fixedSources && <p>原榜会按覆盖数量切换分时来源。这里限定为联合分时、日线＋分钟和联合排序都覆盖的股票，事后复核来源变化的影响。</p>}
    {!pool || !random ? <p>至少要有一天共同覆盖 6 只股票，且全部结算，才能比较整张榜单。</p> : <>
      <p>{dates.map(d => d.slice(5)).join('、')}，共 {data.samples} 只次。每种方法都用相同日期、相同股票，统一在次日 10:00 退出。边界并列时均分剩余名额。</p>
      <p>共同候选平均盈利比例 <b>{rate(pool.profit)}</b>。每天从当日候选中不重复地随机选 3 只，合计盈利比例的中间 90% 范围为 <b>{rate(random.low)} — {rate(random.high)}</b>。这只衡量当期随机波动。</p>
      {data.bestOfMany && <BestOfMany result={data.bestOfMany} />}
      <div className="on-selection-scroll">
        <table aria-label={fixedSources ? '固定分时来源对照' : '同日同股排序比较'}>
          <thead><tr><th>排序依据</th><th>前三盈利比例</th><th>相对候选 / 百分点</th><th>前三日均净收益</th>
            <th>亏损 ≥ 2% 占比</th><th>排名相关</th><th>边界并列</th></tr></thead>
          <tbody>{entries.map(r => {
            const gap = (r.profit - pool.profit) * 100;
            return <tr key={r.method} data-main={r.method === 'original' || r.method === 'selected'}>
              <th scope="row">{methods[r.method] ?? r.method}</th>
              <td><span className="on-hit-track" aria-hidden="true">
                <i style={{ width: rate(random.high - random.low), left: rate(random.low) }} />
                <b style={{ left: rate(r.profit) }} /></span>{rate(r.profit)}</td>
              <td data-change={Math.sign(gap)}>{gap > 0 ? '+' : ''}{gap.toFixed(2)}</td>
              <td data-change={Math.sign(r.net)}>{percent(r.net)}</td><td>{rate(r.loss)}</td>
              <td>{r.ic == null ? '收益相同' : `${r.ic > 0 ? '+' : ''}${r.ic.toFixed(3)}`}
                {r.icDays < dates.length && <small> · {r.icDays} 日</small>}</td>
              <td>{r.tied} 日</td>
            </tr>;
          })}</tbody>
        </table>
      </div>
      <p>浅色区间表示随机选股范围，竖线表示该方法的盈利比例。排名相关为每日名次与实际扣费收益名次的 Spearman 相关系数均值，正值表示靠前的股票通常收益更高。</p>
      {!!data.unavailable.length && <p>以下方法没有覆盖全部比较日或无法区分股票。{data.unavailable
        .map(r => `${methods[r.method] ?? r.method} ${r.available}/${dates.length} 日`).join('，')}。</p>}
    </>}
  </details>;
}
