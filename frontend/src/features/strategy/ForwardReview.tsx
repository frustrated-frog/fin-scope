import './ForwardReview.css';

export const reviewLabels = {
  WATCH: '继续观察', PRIORITY: '优先复验', REVIEW: '优先排查', INCOMPLETE: '资料待核',
};

type Leg = {
  opening: number; pnl: number; net: number; drawdown: number; fills: number;
  fees: number; turnover: number; unfilled: number; expired: number;
};
type Period = {
  start: string; end: string; days: number; strategy: Leg; control: Leg;
  positionDays: number; fillDays: number; gap: number; drawdownGap: number; benchmark: number | null;
};
export type ForwardReview = {
  verdict: keyof typeof reviewLabels; reason: string; days: number; window: number; blockDays: number;
  total?: Period; blocks?: Period[];
};
type Account = { id: number; control?: boolean; capital: number };
type Props = { review: ForwardReview; versions: Account[] };
const signed = new Intl.NumberFormat('zh-CN', {
  minimumFractionDigits: 2, maximumFractionDigits: 2, signDisplay: 'exceptZero',
});
const precise = new Intl.NumberFormat('zh-CN', { maximumSignificantDigits: 2, signDisplay: 'exceptZero' });

export function reviewRate(value: number | null, points = false) {
  if (value == null) {
    return <span title="缺少同期沪深 300">缺基准</span>;
  }
  const small = value !== 0 && Math.abs(value) < .00005;
  const text = (small ? precise : signed).format(value * 100);
  return <span className={value > 0 ? 'positive' : value < 0 ? 'negative' : undefined}>
    {text}{!points && '%'}
  </span>;
}

function Context({ review, versions }: Props) {
  const main = versions.find(v => !v.control);
  const peer = versions.find(v => v.control);
  const period = review.total;
  return <div className="dr-context">主账户 #{main?.id} · 对照 #{peer?.id}
    {main && peer && main.capital === peer.capital && ' · 各 ' + main.capital.toLocaleString('zh-CN') + ' 元'}
    {period && <div>{period.start} 至 {period.end} · 模拟收盘 · 沪深 300 {reviewRate(period.benchmark)}</div>}
  </div>;
}

function Differentiation({ total }: { total: Period }) {
  const { strategy, control, fillDays, positionDays } = total;
  const expired = strategy.expired + control.expired;
  return <div className="fr-observed">
    <span>{!strategy.fills && !control.fills ? '两组均无成交' :
      !fillDays && !positionDays ? '成交与持仓均相同' :
        '成交差异 ' + fillDays + ' 日 · 持仓差异 ' + positionDays + ' 日'}</span>
    {expired > 0 && <span>错过撮合窗口 {expired} 笔</span>}
  </div>;
}

export function ReviewPreview({ review, versions }: Props) {
  const { total, verdict, days, window, reason } = review;
  return <div className="fr-preview">
    <Context review={review} versions={versions} />
    <div className="fr-progress">
      <strong data-verdict={verdict}>{reviewLabels[verdict]}</strong>
      <span>{total ? days + ' / ' + window + ' 个共同收盘日' : '等待可核对样本'}</span>
    </div>
    <progress aria-label="共同收盘样本" value={days} max={window} />
    <div className="fr-reason">{reason}</div>
    {total && <>
      <div className="dr-metrics">
        <div>策略扣费<b>{reviewRate(total.strategy.net)}</b></div>
        <div>对照扣费<b>{reviewRate(total.control.net)}</b></div>
        <div>较对照 / 百分点<b>{reviewRate(total.gap, true)}</b></div>
        <div>最大回撤<b>{(total.strategy.drawdown * 100).toFixed(2)}%</b></div>
      </div>
      <Differentiation total={total} />
      <table aria-label="模拟交易概览">
        <thead><tr><th>账户</th><th>成交 / 笔</th><th>税费 / 元</th><th>双边换手</th><th>最大回撤</th></tr></thead>
        <tbody>{([['策略', total.strategy], ['对照', total.control]] as const).map(([label, leg]) =>
          <tr key={label}><th scope="row">{label}</th><td>{leg.fills}</td><td>{leg.fees.toFixed(2)}</td>
            <td>{(leg.turnover * 100).toFixed(2)}%</td><td>{(leg.drawdown * 100).toFixed(2)}%</td></tr>)}</tbody>
      </table>
    </>}
  </div>;
}

export function ForwardReviewDetail({ review, versions }: Props) {
  const { total, verdict, reason, window, blockDays, blocks } = review;
  return <section className="fr-detail" aria-label="前向持续验证">
    <header><h4>前向持续验证 · <span data-verdict={verdict}>{reviewLabels[verdict]}</span></h4>
      <span>{reason}</span></header>
    <Context review={review} versions={versions} />
    {total && <>
      <table aria-label="前向分段比较">
        <thead><tr><th>共同收盘区间</th><th>日数</th><th>策略扣费</th><th>对照扣费</th><th>沪深 300</th>
          <th>较对照 / 百分点</th><th>最大回撤 · 策略 / 对照</th><th>成交差异日</th><th>持仓差异日</th></tr></thead>
        <tbody>{[...(blocks?.length === 2 ? blocks : []), total].map(period =>
          <tr key={period.start + period.end} data-total={period === total}>
            <th scope="row">{period === total ? '合计' : period.start.slice(5) + ' 至 ' + period.end.slice(5)}</th>
            <td>{period.days}</td><td>{reviewRate(period.strategy.net)}</td><td>{reviewRate(period.control.net)}</td>
            <td>{reviewRate(period.benchmark)}</td><td>{reviewRate(period.gap, true)}</td>
            <td>{(period.strategy.drawdown * 100).toFixed(2)}% / {(period.control.drawdown * 100).toFixed(2)}%</td>
            <td>{period.fillDays}</td><td>{period.positionDays}</td>
          </tr>)}</tbody>
      </table>
      <table aria-label="前向交易质量">
        <thead><tr><th>账户</th><th>期初权益 / 元</th><th>扣费净额 / 元</th><th>税费 / 元</th><th>双边换手</th>
          <th>成交 / 笔</th><th>未完全成交 / 笔</th><th>其中错过窗口 / 笔</th></tr></thead>
        <tbody>{([['策略', total.strategy], ['对照', total.control]] as const).map(([label, leg]) =>
          <tr key={label}><th scope="row">{label}</th><td>{leg.opening.toFixed(2)}</td>
            <td className={leg.pnl > 0 ? 'positive' : leg.pnl < 0 ? 'negative' : undefined}>{signed.format(leg.pnl)}</td>
            <td>{leg.fees.toFixed(2)}</td><td>{(leg.turnover * 100).toFixed(2)}%</td>
            <td>{leg.fills}</td><td>{leg.unfilled}</td><td>{leg.expired}</td></tr>)}</tbody>
      </table>
      <Differentiation total={total} />
    </>}
    <details><summary>查看 {blockDays} + {blockDays} 日判断条件和交易口径</summary>
      <p>开户后最近 {window} 个连续共同收盘日分成两段，后段接续前段权益。两组都要有实际成交，
        全期要有成交差异，每段至少一天持仓不同。错过撮合窗口时保留盈亏，继续观察。</p>
      <p>两段均盈利且跑赢对照和沪深 300，全期回撤未扩大，优先复验。
        两段均落后对照和沪深 300，全期回撤未改善，优先排查。其余继续观察。只用于研发排序，不改变账户或冻结计划。</p>
      <p>双边换手为买卖成交额之和除以期初权益。部分成交同时计入成交和未完全成交。最大回撤按各段期初权益和收盘值计算。
        滚动更新会复用历史收盘日。下方交易归因按开户以来的共同结算区间计算。</p>
    </details>
  </section>;
}
