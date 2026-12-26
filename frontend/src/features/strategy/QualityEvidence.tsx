import { useState } from 'react';
import { money, pct, ratio, signed, tone } from './longHorizonReport';
import { allNames, followupNames, supplementCases, type QualityGrowth } from './qualityGrowthReport';

const labels: Record<string, string> = {
  noReport: '缺报表', noDate: '缺有效日期', later: '公告或更新太晚', scope: '非通用报表',
  noAmount: '缺报表金额', invalidSales: '收入不可比', noEstimate: '缺估算输入',
};

function Tests({ data, rule }: { data: QualityGrowth; rule: string }) {
  const { comparison, selections } = data;
  const chosen = selections[rule];
  const extra = rule in followupNames;
  const cases = extra ? supplementCases : [
    [rule + '-EP_ONLY', '所选对原组合'], [rule + '-512890', '所选对基金'],
    ['REPORT-NO_CASH', '财报对去现金'], ['RECENT-LAGGED', '上月对延迟'],
  ];
  return <section className="lh-panel lh-q-table">
    <header><h4>{extra ? '补充六项比较' : allNames[rule]} · 月均收益差</h4><span>{comparison.months} 个完整月 · 单位为百分点</span></header>
    <table aria-label="质量成长月收益差检验">
      <thead><tr><th>比较</th><th>月均差</th><th>95% 区间</th><th>校正后 p 值</th></tr></thead>
      <tbody>{cases.map(([id, name]) => {
        const t = comparison.tests[id];
        return <tr key={id} data-active={extra && id.split('-').includes(rule)}><th scope="row">{name}</th>
          {t.mean != null && t.lower != null && t.upper != null ? <>
            <td className={tone(t.mean)}>{signed(t.mean)}</td>
            <td>{signed(t.lower)} 至 {signed(t.upper)}</td>
            <td>{t.adjusted == null ? '无差异变化' : t.adjusted.toFixed(4)}</td>
          </> : <td colSpan={3}>完整月不足 18 个</td>}
        </tr>;
      })}</tbody>
    </table>
    <p>{extra ? '同一段历史追加检验，高亮所选规则参与的比较。' : '后两行固定检验现金流和估算时点。'}
      按三个月成块重抽一万次，批内 {extra ? 6 : 12} 项比较做 Holm 校正，双侧门槛 0.05。</p>
    <p>{allNames[rule]}的 {money(chosen.total)} 个目标席次里，{money(chosen.missing)} 个缺少可比数据，{money(chosen.changed)} 个与原组合不同。
      下表按信号前 60 个交易日沪深 300 涨跌分组，统计各组随后一个月的平均收益。</p>
    <table aria-label="市场状态与次月表现">
      <thead><tr><th>信号时状态</th><th>月数</th><th>所选规则</th><th>原组合</th><th>512890</th></tr></thead>
      <tbody>{['up', 'down'].map(id => {
        const state = comparison.states[id];
        return <tr key={id}><th scope="row">{id === 'up' ? '上涨或持平' : '下跌'}</th><td>{state.months}</td>
          {[rule, 'EP_ONLY', '512890'].map(k => {
            const v = state.means[k];
            return v == null ? <td key={k}>无样本</td> :
              <td key={k} className={tone(v)}>{pct(v)}</td>;
          })}</tr>;
      })}</tbody>
    </table>
  </section>;
}

function Availability({ data }: { data: QualityGrowth }) {
  const stats = data.summary.coverage;
  const [day, setDay] = useState(stats.poorest);
  const row = data.signals.find(s => s.day === day) ?? data.signals[0];
  const counts = Object.keys(labels);
  return <section className="lh-panel lh-q-table">
    <header><h4>信号日的财务覆盖</h4><select aria-label="财报信号日" value={row.day} onChange={e => setDay(e.target.value)}>
      {data.signals.map(s => <option key={s.day} value={s.day}>{s.day} · {ratio(s.matched / s.eligible)}</option>)}
    </select></header>
    <p>报表截至 {row.period}，共同样本最晚公告或更新于 {row.latest ?? '无可用日期'}。
      估算使用 {row.months[0]} 和 {row.months[1]}，再延迟一月使用 {row.months[2]} 和 {row.months[3]}。</p>
    <table aria-label="共同财务样本与中性原因">
      <thead><tr><th>按首个原因计数</th><th>所选月 / 只</th><th>全部 / 股月</th></tr></thead>
      <tbody>{[['可交易', row.eligible, stats.eligible], ['共同有效', row.matched, stats.matched],
        ...counts.filter(k => stats.reasons[k]).map(k => [labels[k], row.reasons[k] ?? 0, stats.reasons[k]]),
      ].map(([name, month, total]) => <tr key={name}>
        <th scope="row">{name}</th><td>{money(Number(month))}</td><td>{money(Number(total))}</td></tr>)}</tbody>
    </table>
    <p>{stats.signals} 个信号中，最低覆盖 {ratio(stats.minimum)}（{stats.poorest}）。
      {stats.insufficient ? stats.insufficient + ' 个月未达门槛。' : '每月至少 100 只，且达到可交易股票一半。'}缺数保留在原池。</p>
    <p>合并财报统一滞后一年，公告和更新均须早于信号日。历史数据来自事后下载，无法确认初次披露值。</p>
  </section>;
}

export function QualityEvidence({ data, rule }: { data: QualityGrowth; rule: string }) {
  const review = data.cashReview;
  return <>
    <div className="lh-pair lh-q-pair"><Tests data={data} rule={rule} /><Availability data={data} /></div>
    <section className="lh-panel lh-notices">
      <header><h4>来源与查账</h4><span>输入 <code>{data.inputDigest.slice(0, 12)}</code>　报告 <code>{data.digest.slice(0, 12)}</code></span></header>
      <p>{['income', 'cash', 'ratios'].map((key, i) => {
        const item = data.inputs[key];
        return ['利润表', '经营现金流', '历史估值'][i] + ' ' + item.parts + ' 期、' + money(item.rows) + ' 条';
      }).join('　·　')}。</p>
      <p>共核对 {money(data.checks.accounts)} 套历史账户、{money(data.checks.accountDays)} 个账户日、
        {money(data.checks.fills)} 笔成交。各账户本金独立，不代表真实交易。</p>
      {review && <>
        <p>特别分红按每股税前金额核对。{review.notices.map(n => <a key={n.code} href={n.url} rel="noreferrer" target="_blank">
          {n.name} {n.ex} · {n.cash.toFixed(2)} 元　</a>)}{allNames[rule]}修订前 {pct(review.before.full[rule])}，
          修订后 {pct(data.launches[0].accounts[rule].base.net)}。</p>
        <p>初算 <code>{review.original.slice(0, 12)}</code>　共 {review.changed} 套收益有变，待核账户从 {review.pendingBefore} 套变为 {review.pendingAfter} 套。
          {review.pendingAfter > 0 && '停牌时只能按最近收盘估值，无法按该价格卖出。'}</p>
      </>}
    </section>
  </>;
}
