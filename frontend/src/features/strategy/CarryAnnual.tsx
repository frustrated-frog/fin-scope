import type { CarryReport, RuleReview } from './carryReport';
import { names, type Part } from './factorReport';
import { money, pct, signed, tone } from './longHorizonReport';

type Choice = { review: RuleReview; year: number; rule: string };
const peers: Record<string, string> = {
  RISK_PATH: 'OVERNIGHT', FIXED: 'OVERNIGHT', LAG_RISK: 'RISK_PATH', BALANCED: '510880',
};

export function Contributions({ gains, losses, label = '' }: Part['attribution'][string] & { label?: string }) {
  return <div className="factor-pnl">{[gains, losses].map((rows, i) =>
    <table key={i} aria-label={label + (i ? '亏损贡献' : '盈利贡献')}>
      <thead><tr><th>证券</th><th>{i ? '亏损最多' : '盈利最多'}</th></tr></thead>
      <tbody>{rows.map(([code, v]) => <tr key={code}><td>{code}</td>
        <td className={tone(v)}>{v > 0 ? '+' : ''}{money(v)}</td></tr>)}</tbody>
    </table>)}</div>;
}

export function CarryAnnual({ data, review, year, rule }: Choice & { data: CarryReport }) {
  const y = review.years[year];
  const peer = peers[rule] ?? 'BALANCED';
  const first = year ? data.dates.indexOf(review.years[year - 1].end) : 0;
  const last = data.dates.indexOf(y.end);
  const months = data.dates.slice(first + 1, last + 1).map((day, i) => {
    const change = (nav: number[]) => (nav[first + i + 1] - nav[first + i]) / nav[first];
    const self = change(data.nav[rule]);
    const other = change(data.nav[peer]);
    return { day, self, other, delta: self - other };
  });
  const weakest = months.reduce((a, b) => a.self <= b.self ? a : b);
  const gap = data.years[year].nets[rule] - data.years[year].nets[peer];
  const profit = y.closing - y.opening;
  return <section className="lh-panel">
    <header><h4>年度复盘 · {names[rule]}</h4><span>{y.start} 至 {y.end} · 元</span></header>
    <table aria-label="年度损益和交易成本">
      <thead><tr><th>期初权益</th><th>期末权益</th><th>净损益</th><th>费用与滑点</th><th>日均仓位</th></tr></thead>
      <tbody><tr><td>{money(y.opening)}</td><td>{money(y.closing)}</td>
        <td className={tone(profit)}>{profit > 0 ? '+' : ''}{money(profit)}</td><td>{money(y.costs)}</td>
        <td>{(y.exposure * 100).toFixed(2)}%</td></tr></tbody>
    </table>
    <p>相对{names[peer] ?? peer} <b className={tone(gap)}>{signed(gap)} 点</b>。自身贡献最低为 {weakest.day.slice(0, 7)}，
      <b className={tone(weakest.self)}>{signed(weakest.self)} 点</b>。</p>
    <table aria-label="年度相对表现最弱月份">
      <thead><tr><th>月末估值</th><th>所选组</th><th>{names[peer] ?? peer}</th><th>差额 / 点</th></tr></thead>
      <tbody>{months.sort((a, b) => a.delta - b.delta).slice(0, 3).map(m => <tr key={m.day}>
        <td>{m.day}</td>{[m.self, m.other, m.delta].map((v, i) => <td key={i} className={tone(v)}>{signed(v)}</td>)}
      </tr>)}</tbody>
    </table>
    <p>列出相对表现最弱的三个月。以各自期初权益为 100，月度贡献相加等于本年收益。成本已扣，按日取分汇总。</p>
    <Contributions label="年度" gains={y.gains} losses={y.losses} />
  </section>;
}

export function CarryLiquidity({ review, year, rule }: Choice) {
  const y = review.years[year];
  return <section className="lh-panel lh-q-table">
    <header><h4>持仓缺价压力 · {names[rule]}</h4><span>仅调整缺价日估值</span></header>
    <table aria-label="持仓缺价与估值压力">
      <thead><tr><th>期间</th><th>缺价天数</th><th>长期记录</th><th>最高占比</th><th>最高占比日</th></tr></thead>
      <tbody>{[y, review].map((row, i) => <tr key={i}>
        <th scope="row">{i ? '全期' : y.start.slice(0, 4)}</th>
        <td>{row.staleDays}</td><td>{row.longGaps}</td><td>{(row.peak * 100).toFixed(2)}%</td>
        <td>{row.peakDay ?? '无缺价市值'}</td>
      </tr>)}</tbody>
    </table>
    <p>持仓缺少有效收盘价或成交量时计为缺价。连续满 20 个交易日起，每只股票每天计一条长期记录。</p>
    <header><h4>估值变化下的最大回撤</h4><span>逐日收盘</span></header>
    <table aria-label="不同缺价估值下的最大回撤">
      <thead><tr><th>期间</th><th>原估值</th><th>按八折</th><th>暂计零</th></tr></thead>
      <tbody>{[y, review].map((row, i) => <tr key={i}>
        <th scope="row">{i ? '全期' : y.start.slice(0, 4)}</th>
        {[row.drawdown, row.haircutDrawdown, row.zeroDrawdown].map((v, j) =>
          <td key={j} className={tone(v)}>{pct(v)}</td>)}
      </tr>)}</tbody>
    </table>
    <p>仓位、成交和现金保持原样，下一次有有效报价时恢复按市价计。暂计零只用于压力测试。年度回撤从期初权益起算。</p>
  </section>;
}
