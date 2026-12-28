import { editions, limits, variants, type Selection } from './earningsLimitReport';
import { money, pct, signed, tone } from './longHorizonReport';

const probability = (p: number | null) => p === null ? '无变异' : p.toFixed(4);

function Notices({ condition, board, edition, series, era, scenario }: Selection) {
  const { main, base } = condition;
  const raw = series.boards.raw.full[main][scenario];
  const event = board.details.find(row => row.rule === main && row.case === scenario);
  const risk = board.risk[main];
  return <section className="lh-panel lh-q-table">
    <header><h4>公告复核 · {condition.name}</h4><span>全期主组</span></header>
    <table aria-label="记账口径全期差异"><thead><tr>
      <th>口径</th><th>净收益</th><th>较初版 / 点</th><th>同条件原组</th><th>标记 / 项</th>
    </tr></thead><tbody>{variants(era).map(k => {
      const full = series.boards[k]!.full;
      const row = full[main][scenario];
      const change = row.net - raw.net;
      return <tr key={k} data-active={k === edition}>
        <th>{editions[k]}</th><td className={tone(row.net)}>{pct(row.net)}</td>
        <td className={tone(change)}>{k === 'raw' ? '初版' : signed(change, 3)}</td>
        <td className={tone(full[base][scenario].net)}>{pct(full[base][scenario].net)}</td><td>{row.pending}</td>
      </tr>;
    })}</tbody></table>
    {event ? <p>东兴证券 {money(event.surrendered!)} 股于 2026-10-29 换入中金公司 {money(event.issued!)} 股。
      {event.sales?.map(s => <span key={s.day}>{s.day} 模拟卖出 {money(s.quantity)} 股，扣费后
        {money((s.grossCents - s.feeCents) / 100)} 元。</span>)}
      {event.cashShares && <span>药明康德 {event.cashShares} 股，按合计分红的 80% 确认应收
        {money(event.creditCents! / 100)} 元。</span>}</p> :
      <p>{edition === 'raw' && (risk.conflicts || risk.writeDowns)
        ? '本组原账含分红冲突或换股减记，可切换至公告修订查看当期持仓。'
        : '本段所选全期账户未发生上述两项记账修订。'}</p>}
    <small>本组含全部起点和五类情景，共 {risk.pending} 本有标记。未参与配股 {risk.rights} 条，分红冲突 {risk.conflicts} 条，
      减记 {risk.writeDowns} 条，长期无交易 {risk.longGaps} 个持仓日，末日无成交 {risk.endStale} 条。</small>
    {era === 'latest' && <small>换股比例为每股 0.4376 股，尾数实际分配未知。两种结果均为历史估算，停牌按原价冻结。</small>}
  </section>;
}

function Tests({ condition, series, board }: Selection) {
  const index = limits.indexOf(condition);
  const rows = !index ? series.tests.slice(0, 1) : series.tests.slice(3 * index - 2, 3 * index + 1);
  const { BALANCED, DUAL } = board.interaction;
  return <section className="lh-panel lh-q-table">
    <header><h4>原账月度差异 · {rows[0].months} 个完整月</h4><span>标准成本 · 40 项校正</span></header>
    <table aria-label="限制条件配对检验"><thead><tr>
      <th>差额</th><th>月均 / 点</th><th>95% 区间 / 点</th><th>原始 p</th><th>校正 p</th>
    </tr></thead><tbody>{rows.map((row, i) =>
      <tr key={row.left + row.right}><th>{['主组减同条件原组', '主组减未限制主组', '原组减未限制原组'][i]}</th>
        <td className={tone(row.mean)}>{signed(row.mean)}</td>
        <td>{signed(row.lower)} 至 {signed(row.upper)}</td>
        <td>{probability(row.p)}</td><td>{probability(row.adjusted)}</td>
      </tr>)}</tbody></table>
    <p>每个二级行业最多 3 席，未知行业合并计算。盈利改善要求估算盈利为正且近期增长。行业名单可能过旧，目标席位不等于实际权重。</p>
    <p>两项限制的交互差 · 当前口径标准成本　主组 <b className={tone(DUAL)}>{signed(DUAL)} 点</b>，
      原组 <b className={tone(BALANCED)}>{signed(BALANCED)} 点</b>。</p>
    <small>交互差等于两项同时减去两种单项收益，再加未限制收益。初版 22 项与新增 18 项合并校正。
      三个月分块抽样 10,000 次，公告修订不重复检验。事后比较无法消除选题偏差。</small>
  </section>;
}

export function EarningsLimitChecks(props: Selection) {
  return <><Notices {...props} /><Tests {...props} /></>;
}
