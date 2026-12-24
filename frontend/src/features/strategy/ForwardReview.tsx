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
const openingLabels = {
  PLANNED: '尚未调度', FETCHING: '取价中', WAITING: '等候行情', VERIFYING: '核验权益',
  MATCHED: '撮合完成', CONFLICT: '账户状态变更', ERROR: '处理异常', LATE_WRITE: '写入超时',
};
type OpeningAudit = {
  day: string; account: number; frozen: string; rounds: number; first: string | null; last: string | null;
  phase: keyof typeof openingLabels; finished: string | null; rightsPending: boolean; expired: boolean;
  required: number; ready: number; missing: { code: string; reason: string }[];
};
type MissedOpening = {
  day: string;
  accounts: { account: number; codes: string[]; phase: keyof typeof openingLabels | null; rounds: number | null }[];
};
type RecentLeg = {
  opening: number; net: number; pnl: number; beforeFees: number; fees: number; fills: number; repurchases: number;
};
export type RecentPair = { unavailable: string } | {
  start: string; end: string; strategy: RecentLeg; control: RecentLeg; benchmark: number | null;
  grossGap: number; feeSaving: number; pnlGap: number; reason: string | null;
  stocks?: { code: string; strategy: number; control: number; gap: number }[];
  attributionIssue?: string;
  coverage?: { observed: number; expected: number; missingCloses: string[]; stale: number };
};
export type ForwardReview = {
  verdict: keyof typeof reviewLabels; reason: string; days: number; window: number; blockDays: number;
  total?: Period; blocks?: Period[]; opening?: OpeningAudit[]; lastMissedOpening?: MissedOpening;
  recent?: RecentPair | null;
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

function amount(value: number) {
  return <span className={value > 0 ? 'positive' : value < 0 ? 'negative' : undefined}>{signed.format(value)}</span>;
}

export function RecentPairReview({ result }: { result?: RecentPair | null }) {
  if (result === undefined) {
    return null;
  }
  if (!result || 'unavailable' in result) {
    return <p>近三日对照待补齐 · {result?.unavailable ?? '需要连续四个共同收盘点'}</p>;
  }
  const { coverage, stocks, strategy, control } = result;
  const labels = coverage ? ['最短持有', '同步原规则'] : ['主策略', '对照'];
  return <section className="fr-recent" aria-label="近三日模拟对照">
    <div className="fr-observed">
      <strong>近三日模拟 · {result.start} 至 {result.end} 收盘</strong>
      <span>沪深 300 {reviewRate(result.benchmark)}</span>
    </div>
    {coverage && <p>五分钟记录 {coverage.observed} / {coverage.expected} 个时点
      {coverage.missingCloses.length > 0 && ' · 缺少收盘 ' + coverage.missingCloses.join('、')}
      {coverage.stale > 0 && ' · 旧价或权益待核 ' + coverage.stale + ' 次'}
      {coverage.observed < coverage.expected && ' · 按两端估值计算，缺口未补成交'}</p>}
    <table aria-label="近三日扣费前后对照">
      <thead><tr><th>规则</th><th>期初 / 元</th><th>成交 / 笔</th><th>扣费前 / 元</th>
        <th>税费 / 元</th><th>扣费后 / 元</th><th>收益率</th></tr></thead>
      <tbody>{[strategy, control].map((leg, index) =>
        <tr key={labels[index]}><th scope="row">{labels[index]}</th><td>{leg.opening.toFixed(2)}</td>
          <td>{leg.fills}</td><td>{amount(leg.beforeFees)}</td><td>{leg.fees.toFixed(2)}</td>
          <td>{amount(leg.pnl)}</td><td>{reviewRate(leg.net)}</td></tr>)}</tbody>
    </table>
    <div className="fr-bridge">
      <span>扣费前差额 {amount(result.grossGap)} 元</span>
      <span>费用影响 {amount(result.feeSaving)} 元</span>
      <strong>扣费后差额 {amount(result.pnlGap)} 元</strong>
    </div>
    {result.reason && <p className="fr-caution">{result.reason}</p>}
    {coverage && <p>当日卖出后又买回同一只股票，最短持有 {strategy.repurchases} 次，原规则 {control.repurchases} 次。
      每股每日计一次。同步对照缺少逐股估值，仅比较账户总额。</p>}
    {result.attributionIssue && <p>{result.attributionIssue}</p>}
    {!!stocks?.length && <table aria-label="近三日单股差额">
      <thead><tr><th>证券 · 按绝对差额取前三</th><th>主策略 / 元</th><th>对照 / 元</th><th>扣费后差额 / 元</th></tr></thead>
      <tbody>{stocks.map(stock => <tr key={stock.code}><th scope="row">{stock.code}</th>
        <td>{amount(stock.strategy)}</td><td>{amount(stock.control)}</td><td>{amount(stock.gap)}</td></tr>)}</tbody>
    </table>}
    <p>差额按{labels[0]}减{labels[1]}计算，费用节省计正。收益率各用期初权益，三日结果仅供复盘。</p>
  </section>;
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
    {expired > 0 && <span>错过撮合窗口 {expired} 条</span>}
  </div>;
}

function openingState(row: OpeningAudit) {
  if (row.expired) {
    return row.rounds ? '截止时 · ' + openingLabels[row.phase] : '已截止 · 无调度记录';
  }
  if (row.phase === 'MATCHED') {
    return (row.required ? '撮合完成' : '无需交易') + (row.finished ? ' ' + row.finished.slice(11, 19) : '');
  }
  return openingLabels[row.phase];
}

function OpeningHistory({ review, versions }: Props) {
  const { total, opening, lastMissedOpening: miss } = review;
  const expired = total && (total.strategy.expired > 0 || total.control.expired > 0);
  if (!opening?.length && !expired && !miss) {
    return null;
  }
  const ordered = [...versions].sort((a, b) => Number(!!a.control) - Number(!!b.control));
  const unknown = miss ? miss.accounts.some(row => !row.phase) : !opening?.length;
  return <div className="fr-opening">
    {miss && <details className="fr-missed" key={miss.day + '/' + miss.accounts.map(a => a.account).join('/')}>
      <summary>最近错过开盘窗口 · {miss.day} · {miss.accounts.reduce((n, row) => n + row.codes.length, 0)} 条</summary>
      {miss.accounts.map(row => <div key={row.account}>
        <strong>{versions.find(v => v.id === row.account)?.control ? '对照' : '策略'} #{row.account}</strong>
        <span>{row.codes.length} 条 · {row.phase ? openingLabels[row.phase] + ' · 调度 ' + row.rounds + ' 轮' : '无逐户调度记录'}</span>
        <div>{row.codes.join('　')}</div>
      </div>)}
    </details>}
    {(expired || miss) && <div className="fr-note">错过窗口按各账户计划涉及的目标与持仓证券计数，不能据此推算委托笔数。
      {unknown && '旧档案未记录逐户取价进度，无法确认每只证券的原因。'}</div>}
    {!!opening?.length && <>
      <div className="fr-opening-heading"><strong>最近一次开盘调度</strong>
        <span>模拟交易 · 北京时间 · 首根五分钟行情 · 09:40 截止</span></div>
      <table aria-label="模拟开盘调度">
        <thead><tr><th>账户</th><th>交易日</th><th>冻结时间</th><th>首次 / 最近调度</th>
          <th>轮次</th><th>行情就绪 / 所需</th><th>处理进度</th></tr></thead>
        <tbody>{ordered.map(v => {
          const row = opening.find(o => o.account === v.id);
          return <tr key={v.id}>
            <th scope="row">{v.control ? '对照' : '策略'} #{v.id}</th>
            {row ? <>
              <td>{row.day}</td><td title={row.frozen}>{row.frozen.slice(5, 19).replace('T', ' ')}</td>
              <td>{row.first && row.last ? row.first.slice(11, 19) + ' / ' + row.last.slice(11, 19) : '无调度记录'}</td>
              <td>{row.rounds}</td><td>{row.required ? row.ready + ' / ' + row.required + ' 只' : '无需取价'}</td>
              <td data-warning={row.expired || row.phase === 'ERROR' || row.phase === 'CONFLICT'}>
                {openingState(row)}{row.rightsPending && <div>撮合时权益待核</div>}
              </td>
            </> : <td colSpan={6}>该账户暂无开盘调度记录</td>}
          </tr>;
        })}</tbody>
      </table>
      {opening.filter(row => row.rounds && row.missing.length).map(row =>
        <details key={row.account}>
          <summary>#{row.account} · {row.day} · 查看 {row.missing.length} 只证券的行情缺口</summary>
          <ul>{row.missing.map(item => <li key={item.code}><span>{item.code}</span> {item.reason}</li>)}</ul>
        </details>)}
      <div className="fr-note">各账户单独记录最近一次计划。09:39:30 起可用已到齐的部分行情撮合，实际成交以交易明细为准。</div>
    </>}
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
          <th>成交 / 笔</th><th>未完全成交 / 条</th><th>其中错过窗口 / 条</th></tr></thead>
        <tbody>{([['策略', total.strategy], ['对照', total.control]] as const).map(([label, leg]) =>
          <tr key={label}><th scope="row">{label}</th><td>{leg.opening.toFixed(2)}</td>
            <td className={leg.pnl > 0 ? 'positive' : leg.pnl < 0 ? 'negative' : undefined}>{signed.format(leg.pnl)}</td>
            <td>{leg.fees.toFixed(2)}</td><td>{(leg.turnover * 100).toFixed(2)}%</td>
            <td>{leg.fills}</td><td>{leg.unfilled}</td><td>{leg.expired}</td></tr>)}</tbody>
      </table>
      <Differentiation total={total} />
    </>}
    <RecentPairReview result={review.recent} />
    <OpeningHistory review={review} versions={versions} />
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
