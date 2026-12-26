import { incomeRules, markNames, peers, periods, type Era, type IncomePart, type IncomeReport } from './incomeReport';
import { pct, ratio, signed, tone } from './longHorizonReport';

export function IncomeRisks({ part, rule, fund }: { part: IncomePart; rule: string; fund: string }) {
  const { full, rolling } = part.liquidity[rule];
  const base = full.scenarios.book;
  const first = part.launches[0];
  const stress = { base: '标准成本', friction: '双倍摩擦', delay: '晚一天', smaller: '10 万元', larger: '100 万元' };
  return <div className="lh-pair lh-q-pair">
    <section className="lh-panel lh-q-table">
      <header><h4>{incomeRules[rule]} · 无成交持仓</h4><span>仅改变当天估值</span></header>
      <dl className="lh-kpis">
        <div><dt>涉及交易日</dt><dd>{full.staleDays}</dd></div>
        <div><dt>最长连续 / 日</dt><dd>{full.duration}</dd></div>
        <div><dt>最高占净值</dt><dd>{ratio(full.maxShare)}</dd></div>
        <div><dt>期末占净值</dt><dd>{ratio(full.endShare)}</dd></div>
      </dl>
      <p>{full.maxDay ? full.maxDay + ' 有 ' + full.maxCount + ' 只无成交持仓，占比达到峰值。' : '本段没有无成交持仓。'}
        共 {full.longDays} 天有个股已连续至少 20 个交易日无成交。</p>
      <table aria-label="无成交持仓估值压力">
        <thead><tr><th>估值</th><th>全段收益</th><th>全段回撤</th><th>一年最差</th><th>一年胜 {fund}</th></tr></thead>
        <tbody>{(['book', 'discount', 'zero'] as const).map(k => {
          const row = full.scenarios[k];
          const starts = rolling[k];
          return <tr key={k}><th scope="row">{markNames[k]}</th>
            {[row.net, row.drawdown, starts.minimum].map((x, i) => <td key={i} className={tone(x)}>{pct(x)}</td>)}
            <td>{starts.wins[fund]} / {rolling.count}</td></tr>;
        })}</tbody>
      </table>
      <p>{rolling.stale} 个一年起点发生过持仓无成交，其中 {rolling.ending} 个在期末仍有无成交持仓。
        折价只用于风险测算，恢复成交后按原收盘估值，委托和现金保持不变。</p>
      <p><strong>账面回撤从 {base.peak} 到 {base.trough}。</strong>
        {base.recovery ? base.recovery + ' 回到此前高点。' : '截至 ' + first.end + ' 未回到此前高点。'}</p>
    </section>
    <section className="lh-panel lh-q-table">
      <header><h4>成交与本金压力</h4><span>与 {fund} 同期比较 · 差值为百分点</span></header>
      <table aria-label="分红强度全期与一年压力">
        <thead><tr><th>情景</th><th>全期收益</th><th>与基金差</th><th>一年胜基金</th><th>一年亏损</th></tr></thead>
        <tbody>{Object.entries(stress).map(([k, name]) => {
          const row = first.accounts[rule][k];
          const stats = part.summary.rolling[rule][k];
          const gap = row.net - first.references[fund];
          return <tr key={k}><th scope="row">{name}</th><td className={tone(row.net)}>{pct(row.net)}</td>
            <td className={tone(gap)}>{signed(gap)}</td><td>{stats.wins[fund]} / {stats.count}</td>
            <td>{stats.losses} / {stats.count}</td></tr>;
        })}</tbody>
      </table>
      <p>同起点的五种情景共用目标名单，分别计算整手、资金、税费和滑点。股息按八成计应收，不提前再投资。</p>
      <p>五组全部情景共核对 {part.checks.fills.toLocaleString('zh-CN')} 笔成交，
        {part.checks.ticks > 0 && <>按前收盘复核 {part.checks.ticks} 条参考价，涉及 {part.checks.dualLimits} 笔委托。</>}
        放弃配股 {part.events.RIGHTS_DECLINED ?? 0} 次，停牌派息 {part.events.HALT_CASH ?? 0} 次，停牌转增 {part.checks.haltBonus} 次，含重复起点。</p>
      <p>分配基数与除息参考有差异的记录 {part.events.basisGaps ?? 0} 次。仍有 {part.summary.pending[rule]} 套所选规则账本存在长期缺价、期末无成交或未确认权益。</p>
    </section>
  </div>;
}

export function IncomeEvidence({ data, era, rule }: { data: IncomeReport; era: Era; rule: string }) {
  const part = data.parts[era];
  const { comparison, audit, selections, checks } = part;
  const { coverage } = part.summary;
  const { review } = audit;
  const first = part.launches[0];
  const ref = rule === 'BALANCED' ? 'INCOME' : rule;
  const effect = audit.effects[ref].full;
  const target = selections[rule];
  const original = review.original[rule];
  const after = first.accounts[rule].base.net;
  return <div className="lh-pair lh-q-pair">
    <section className="lh-panel lh-q-table">
      <header><h4>三项等权减对照 · 月均收益差</h4><span>单位为百分点 · 三段共 18 项</span></header>
      <table aria-label="分红强度月度统计">
        <thead><tr><th>对照</th><th>月均差</th><th>95% 区间</th><th>校正 p 值</th></tr></thead>
        <tbody>{peers(era).map(k => {
          const t = comparison.tests['BALANCED-' + k];
          return <tr key={k} data-active={k === ref}>
            <th scope="row">{incomeRules[k] ?? k}</th>
            {t.adjusted === null ? <td colSpan={3}>样本差异不足</td> : <>
              <td className={tone(t.mean!)}>{signed(t.mean!)}</td>
              <td>{signed(t.lower!)} 至 {signed(t.upper!)}</td><td>{t.adjusted.toFixed(4)}</td></>}
          </tr>;
        })}</tbody>
      </table>
      <p>{comparison.months} 个完整月，按连续三个月循环重采样 10,000 次。区间为逐项估计，双侧 p 值经 Holm 校正。
        {era === 'latest' && '2026 年 12 月仅计入累计收益。'}</p>
      <p><strong>三项等权减{incomeRules[ref]}共 {signed(effect.net)} 个百分点。</strong>
        仅主组合持有 {signed(effect.added)}，仅对照持有 {signed(effect.omitted)}，共同持有 {signed(effect.shared)}。按逐股逐日损益差计算。</p>
      <p>持续分红要求前面三个完整年度每年都有现金分红。价格强度以 36 个月对沪深 300 回归，用过去一年略去最近一个月后的残差均值除以其样本标准差。</p>
    </section>
    <section className="lh-panel">
      <header><h4>{incomeRules[rule]} · 样本与修正</h4><span>{periods[era].label} · 历史研究</span></header>
      <p>原可选 {coverage.eligible.toLocaleString('zh-CN')} 个股票月，满 36 个月的有 {coverage.complete.toLocaleString('zh-CN')} 个，
        月内最低 {coverage.minimum} 只，门槛 100 只。连续三年派息的占 {ratio(coverage.payers / coverage.complete)}。
        {coverage.missing} 个股票月的分配信息无法核对，派息项按零处理。</p>
      <p>全段 {target.total} 个名额中有 {target.paid} 个满足连续分红。复核后更换 {audit.changes[rule]} 个名额，
        净收益从 <b className={tone(original)}>{pct(original)}</b> 变为 <b className={tone(after)}>{pct(after)}</b>。</p>
      <p>五组共 {checks.accounts.toLocaleString('zh-CN')} 套账户，{review.changed} 套收益改变。
        未解释权益 {review.unresolvedBefore} → {review.unresolvedAfter} 次，含估值疑点的账户 {review.pendingBefore} → {review.pendingAfter} 套。</p>
      <table aria-label="分红强度截断历史检查">
        <thead><tr><th>只保留至</th><th>当时信号 / 月</th><th>一致账户 / 套</th></tr></thead>
        <tbody>{audit.prefixes.map(c => <tr key={c.through}><th scope="row">{c.through}</th>
          <td>{c.signals}</td><td>{c.paths}</td></tr>)}</tbody>
      </table>
      <p>截断检查通过仍可能存在供应商事后回填。复核版 <code>{data.digest.slice(0, 12)}</code>，原档 <code>{data.reviewOf.slice(0, 12)}</code>。</p>
    </section>
  </div>;
}
