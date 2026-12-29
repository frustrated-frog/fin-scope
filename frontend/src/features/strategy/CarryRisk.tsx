import type { CarryReport, Reinvested } from './carryReport';
import { ExperimentReturnChart } from './ExperimentReturnChart';
import { names } from './factorReport';
import { money, pct, signed, tone } from './longHorizonReport';

type Choice = { data: CarryReport; rule: string };

export function CarryPolicy({ data, rule, paid, active, select }: Choice & {
  paid: Reinvested; active: boolean; select: (value: boolean) => void;
}) {
  const before = data.metrics[rule].base;
  const after = paid.metrics[rule].base;
  const difference = after.annualized - before.annualized;
  return <div className="lh-line factor-policy">
    <nav aria-label="股息处理">
      <button type="button" aria-pressed={!active} onClick={() => select(false)}>只计应收</button>
      <button type="button" aria-pressed={active} onClick={() => select(true)}>确认派发后再投</button>
    </nav>
    <span>再投后年化变化 <b className={tone(difference)}>{signed(difference)} 点</b></span>
    <span>独立核对通过 {paid.payments.confirmed} / {paid.payments.events} 个事件，{paid.payments.later} 个晚于除息日派发</span>
  </div>;
}

export function CarryChart({ data, rule }: Choice) {
  const { dates, nav } = data;
  const m = data.metrics[rule].base;
  const points = dates.map((at, i) => ({ at, equity: nav[rule][i] * m.capital,
    control: nav['510880'][i] * m.capital, benchmark: nav['000300'][i] * m.capital }));
  return <section className="lh-panel lh-chart">
    <header><h4>一次入金 · {names[rule]}</h4><span>月末及末次收盘 · 费用已扣</span></header>
    <ExperimentReturnChart key={rule} points={points} capital={m.capital} name={names[rule]}
      controlLabel="510880" benchmarkLabel="沪深 300" multiYear />
    <p>逐日最大回撤 <b className={tone(m.drawdown)}>{pct(m.drawdown)}</b>。前高 {m.high}，谷底 {m.low}，
      {m.recovery ? m.recovery + ' 收复前高' : '截至期末未恢复'}。</p>
  </section>;
}

export function CarryRisk({ data, rule, paid }: Choice & { paid?: Reinvested }) {
  const m = data.metrics[rule].base;
  const receipts = paid?.metrics[rule].base;
  const rows = data.windows[rule];
  return <>
    <section className="lh-panel">
      <header><h4>连续持有风险 · {names[rule]}</h4><span>每月滚动 · 仅完整月份</span></header>
      <table aria-label="连续持有最差区间">
        <thead><tr><th>持有</th><th>盈利 / 总数</th><th>胜指数</th><th>中位数</th><th>最差</th><th>最差区间</th></tr></thead>
        <tbody>{rows.map(w => <tr key={w.months}>
          <th scope="row">{w.months / 12} 年</th><td>{w.positive} / {w.count}</td><td>{w.beats}</td>
          <td className={tone(w.median)}>{pct(w.median)}</td><td className={tone(w.worst)}>{pct(w.worst)}</td>
          <td title={w.start + ' 至 ' + w.end}>{w.start.slice(0, 7)} 至 {w.end.slice(0, 7)}</td>
        </tr>)}</tbody>
      </table>
      <p>连续 12 个月跑赢沪深 300 至少 50 个百分点的区间有 <strong>{rows[0].goals} / {rows[0].count}</strong> 个。
        各期收益按持有时长累计。窗口重叠，历史比例不能预测未来胜率。</p>
    </section>
    <section className="lh-panel">
      <header><h4>期末资金 · {names[rule]}</h4><span>元 · 不追加本金</span></header>
      <table aria-label="期末权益与应收">
        <thead><tr><th>期末权益</th><th>其中现金</th><th>其中应收股息</th><th>剔除应收后收益</th></tr></thead>
        <tbody><tr><td>{money(m.equity)}</td><td>{money(m.cash)}</td><td>{money(m.receivable)}</td>
          <td className={tone(m.withoutReceivable)}>{pct(m.withoutReceivable)}</td></tr></tbody>
      </table>
      {receipts ? <p>累计 {receipts.confirmed} / {receipts.credits} 笔股息在派发日收盘后转入现金，
        合计 <strong>{money(receipts.settled)} 元</strong>。按税前金额八折计，其余仍为应收。再投后有 {receipts.changed} 个月的目标列表变化。</p> :
        <p>分红到账日期不完整，预扣后的应收计入权益，全期不可用于买入。剔除应收仅调整期末估值。</p>}
      <p>持仓中有 {m.staleDays} 天出现缺价，{m.longGaps} 条长期缺价记录。
        {money(data.checks.accounts)} 本账共核对 {money(data.checks.priceChecks)} 笔成交。</p>
    </section>
  </>;
}

export function CarryTests({ data }: { data: CarryReport }) {
  return <section className="lh-panel">
    <header><h4>固定检验 · {names[data.tested]}</h4><span>{data.tests.BALANCED.months} 个完整月 · 百分点</span></header>
    <table aria-label="隔夜原仓位相对对照的月收益差">
      <thead><tr><th>对照</th><th>月均差</th><th>95% 区间</th><th>校正后 p</th></tr></thead>
      <tbody>{['BALANCED', '510300', '510880'].map(k => {
        const t = data.tests[k];
        return <tr key={k}><th scope="row">{names[k] ?? k}</th>
          <td className={tone(t.mean)}>{signed(t.mean, 3)}</td>
          <td>[{signed(t.lower, 3)}, {signed(t.upper, 3)}]</td><td>{t.adjusted.toFixed(4)}</td></tr>;
      })}</tbody>
    </table>
    <p>固定比较隔夜原仓位与三组对照。按三个月分块重采样 10,000 次。Holm 校正仅覆盖本表三项，
      未计入此前筛选成本。所有结果沿用已看过的历史数据。</p>
  </section>;
}
