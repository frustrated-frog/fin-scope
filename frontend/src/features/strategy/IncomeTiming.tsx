import { periods, type Era, type IncomeReport } from './incomeReport';
import { delays, keyFor, validOpeningStudy, type TimingPart } from './incomeTimingReport';
import { money, pct, signed, tone } from './longHorizonReport';

function Grid({ part, cost, fund }: { part: TimingPart; cost: number; fund: string }) {
  const title = cost === 1 ? '标准佣金与滑点' : '双倍佣金与滑点';
  const rows = delays.map(day => part.summary[keyFor(cost, day)]);
  const low = rows.reduce((worst, r) => r.full.net < worst.full.net ? r : worst);
  return <section className="lh-panel lh-q-table">
    <header><h4>{title}</h4><span>全期同时胜两只基金 {rows.filter(r => r.leads).length} / 5</span></header>
    <table aria-label={title + '开盘日对照'}>
      <thead><tr><th>开盘</th><th>净收益</th><th>最大回撤</th><th>比风格 / 点</th>
        <th>胜风格</th><th>胜宽基</th><th>亏损</th><th>最差一年</th></tr></thead>
      <tbody>{rows.map(r => {
        const gap = r.gaps[fund];
        return <tr key={r.delay}>
          <th scope="row">第 {r.delay} 日</th>
          <td className={tone(r.full.net)}>{pct(r.full.net)}</td>
          <td className={tone(r.full.drawdown)}>{pct(r.full.drawdown)}</td>
          <td className={tone(gap)}>{signed(gap, Math.abs(gap) < .001 ? 3 : 2)}</td>
          <td>{r.wins[fund]}</td><td>{r.wins['510300']}</td><td>{r.losses}</td>
          <td className={tone(r.minimum)}>{pct(r.minimum)}</td>
        </tr>;
      })}</tbody>
    </table>
    <p>最低全期净收益 <b className={tone(low.full.net)}>{pct(low.full.net)}</b>，比风格基金
      <b className={tone(low.gaps[fund])}> {signed(low.gaps[fund], Math.abs(low.gaps[fund]) < .001 ? 3 : 2)}</b> 点，
      比宽基 <b className={tone(low.gaps['510300'])}>{signed(low.gaps['510300'])}</b> 点。</p>
  </section>;
}

function Breakdown({ part }: { part: TimingPart }) {
  const { attribution: { full, annual, positive, negative } } = part;
  return <div className="lh-pair lh-q-pair">
    <section className="lh-panel lh-q-table">
      <header><h4>第 1 日减第 2 日 · 标准成本</h4><span>全期差 <b className={tone(full.net)}>{signed(full.net)} 点</b></span></header>
      <table aria-label="开盘时点按年贡献差">
        <thead><tr><th>年度</th><th>仅第 1 日组合</th><th>仅第 2 日组合</th><th>共同持有</th><th>合计 / 点</th></tr></thead>
        <tbody>{Object.entries(annual).map(([year, a]) =>
          <tr key={year}><th scope="row">{year}</th>{[a.added, a.omitted, a.shared, a.net].map((v, i) =>
            <td key={i} className={tone(v)}>{signed(v)}</td>)}</tr>)}</tbody>
      </table>
      <p>按逐日损益差除以起始本金，首尾年只计区间内交易日。第 2 日组合独有的损益已反向计入。</p>
    </section>
    <section className="lh-panel lh-q-table">
      <header><h4>哪些股票影响了差额</h4><span>标准成本 · 各列最多五只</span></header>
      <table aria-label="开盘时点个股贡献差">
        <thead><tr><th>拉大差额</th><th>贡献 / 点</th><th>缩小差额</th><th>贡献 / 点</th></tr></thead>
        <tbody>{Array.from({ length: Math.max(positive.length, negative.length) }, (_, i) =>
          <tr key={i}><th scope="row">{positive[i]?.code ?? '—'}</th>
            <td className="lh-up">{positive[i] ? signed(positive[i].contribution) : '—'}</td>
            <td>{negative[i]?.code ?? '—'}</td><td className="lh-down">{negative[i] ? signed(negative[i].contribution) : '—'}</td>
          </tr>)}</tbody>
      </table>
      <p>交易时点改变成交价、可用资金和后续持仓。差额包含这些影响，不能直接当作某天开盘的收益规律。</p>
    </section>
  </div>;
}

export function IncomeTiming({ data, era }: { data: IncomeReport; era: Era }) {
  const stress = data.openingStress;
  if (data.timingError) {
    return <p role="alert">{data.timingError}</p>;
  }
  if (!stress) {
    return <p role="status">该截点暂无开盘时点复验。</p>;
  }
  if (!validOpeningStudy(data, stress)) {
    return <p role="alert">开盘压力与原起点、基金参照或归因不一致，已暂停展示该附件。</p>;
  }
  const { fund } = periods[era];
  const base = data.parts[era].launches[0].references;
  const part = stress.parts[era];
  const { checks, explained } = part;
  const cases = Object.values(part.summary);
  const pending = cases.reduce((sum, r) => sum + r.pending, 0);
  const unresolved = cases.reduce((sum, r) => sum + r.unresolved, 0);
  return <>
    <div className="lh-pair lh-q-pair">{[1, 2].map(cost => <Grid key={cost} {...{ part, cost, fund }} />)}</div>
    <section className="lh-panel">
      <header><h4>三项等权 · 固定月末名单</h4><span>
        风格 {fund} <b className={tone(base[fund])}>{pct(base[fund])}</b>　宽基 510300 <b className={tone(base['510300'])}>{pct(base['510300'])}</b>
      </span></header>
      <p>每月按同一交易日序号在开盘执行，未成交不顺延。后四列按 {cases[0].count} 个重叠的一年起点统计，胜出与亏损均为次数。事后压力测试不参与选优。</p>
      <p>基准日期不变。共核对 {checks.accounts} 套账本、{money(checks.fills)} 笔成交，{checks.controls} 份原对照逐笔一致。</p>
      <p>长期缺价、期末无成交或权益待核的原账 {pending} 套，权益或减记标记 {unresolved} 次。
        {explained > 0 && <>其中 {explained} 次与 000750 停牌配股吻合，未认购，未调整收益。</>}
        复验 <code>{stress.digest.slice(0, 12)}</code></p>
    </section>
    <Breakdown part={part} />
  </>;
}
