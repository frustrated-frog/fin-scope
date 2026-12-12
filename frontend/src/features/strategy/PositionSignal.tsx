type Execution = {
  outcome: 'FILLED' | 'PARTIAL' | 'UNFILLED' | 'SAMPLE_END' | 'NO_ORDER';
  executionDay?: string;
  shares?: number;
};

type Rotation = {
  candidate: string; candidateName?: string | null; rank: number; candidateRank: number;
  lead?: number; required?: number; qualified?: number; fading?: boolean;
  stock5: number; candidate5: number; hurdle: number | null;
} & ({ kind: 'KEEP' } | ({ kind: 'ROTATE'; purchase: Execution } & Execution));

export type Signal = {
  code: string;
  name?: string | null;
} & (
  | { kind: 'BUDGET'; scale: number; newOnly: boolean; base: number; target: number;
      additions?: number; recoveryStart?: string | null; nextDay?: string; nextExposure?: number }
  | ({ kind: 'VALUE_PICK'; before: number; after: number; pe: number; medianPe: number; industry: string;
       peers: number; period?: string; growing?: number; streak?: number } & Execution)
  | ({ donor: string; donorName?: string | null; momentum: number; gain: number; original: number }
    & ({ kind: 'WINNER_WAIT'; reason: string } | ({ kind: 'WINNER'; weight: number; extra: number } & Execution)))
  | ({ kind: 'DURABLE_PICK'; before: number; after: number; growing: number; streak: number; period: string } & Execution)
  | ({ soldAt: string; momentum: number | null; index20: number | null; reason: string; pullback?: number; today?: number }
    & ({ kind: 'WAIT' } | ({ kind: 'REENTER' } & Execution)))
  | ({ kind: 'PICK'; beforeRank: number; afterRank: number; earnings?: number; cashChange?: number;
       peers?: number; peerGrowth?: number; peerRise?: number; inflowDays?: number; flowShare?: number } & Execution)
  | ({ gain: number; stock5: number; index5: number } & ({ kind: 'EXTEND' } | ({ kind: 'SHORTEN' } & Execution)))
  | Rotation
  | ({ kind: 'SIZE'; rank: number; original: number; weight: number; estimated: number; originalShares: number } & Execution)
  | { kind: 'SIZE_WAIT'; rank: number; original: number; reason: 'CAP' | 'BUDGET' | 'SEATS' | 'LOT' }
  | ({ beforeShares: number; trimShares: number; retreat: number; stock5: number | null; heldAfter?: number; heldDay?: string }
    & ({ kind: 'PROTECT' } | ({ kind: 'TRIM' } & Execution)))
  | { kind: 'SKIP' | 'DELAY'; weight: number }
  | ({ kind: 'RELEASE'; weight: number } & Execution)
  | ({ retreat: number; stock5: number | null; limit?: number; volatility20?: number | null }
    & ({ kind: 'DEFER' } | ({ kind: 'EXIT' } & Execution)))
);

const actions = { SKIP: '未企稳', RELEASE: '反弹放行', DELAY: '暂缓买回', DEFER: '暂缓止盈', EXIT: '触发止盈' };
const skipReasons = {
  CAP: '首位已达仓位上限，或再买一手将超限',
  BUDGET: '末位预算需保留一手及费用',
  LOT: '调整预算后首位仍无法多买一手',
  SEATS: '调整会影响其他席位的整手配置',
};

export const percent = (n: number, digits = 2) => (n * 100).toFixed(digits) + '%';
export const returns = (n: number) => (n > 0 ? '+' : '') + percent(n);

export const sign = (n?: number | null) => n && n > 0 ? 'positive' : n && n < 0 ? 'negative' : undefined;

function outcome(signal: Execution, side: '买入' | '卖出' = '卖出') {
  if (signal.outcome === 'SAMPLE_END') {
    return '段末无次日行情';
  }
  if (signal.outcome === 'NO_ORDER') {
    return side === '卖出' ? '次日无卖单' : '次日无买单';
  }
  const filled = signal.outcome === 'PARTIAL' ? '部分' + side : side;
  return (signal.executionDay?.slice(5) ?? '次日') + ' ' +
    (signal.outcome === 'UNFILLED' ? side + '未成交' : filled + ' ' + signal.shares + ' 股');
}

function RotationRow({ signal }: { signal: Signal & Rotation }) {
  const gap = signal.candidate5 - signal.stock5;
  const reason = signal.hurdle == null ? '整手预算不足' : signal.candidate5 <= 0 ? '候选近五日未涨'
    : gap <= signal.hurdle + 5e-13 ? '领先幅度不足' : signal.lead != null && signal.lead < (signal.required ?? 0) ? '排名未持续'
    : signal.qualified != null ? '达标天数不足' : '未确认转弱';
  return <div className="vc-rotation">
    <div>
      <span>持仓</span><strong>{signal.name ?? signal.code}</strong>
      <span>第 {signal.rank} 名</span><b className={sign(signal.stock5)}>{returns(signal.stock5)}</b>
      {signal.kind === 'ROTATE' && <em>{outcome(signal)}</em>}
    </div>
    <div>
      <span>候选</span><strong>{signal.candidateName ?? signal.candidate}</strong>
      <span>第 {signal.candidateRank} 名</span><b className={sign(signal.candidate5)}>{returns(signal.candidate5)}</b>
      {signal.kind === 'ROTATE' && <em>{outcome(signal.purchase, '买入')}</em>}
    </div>
    {signal.lead != null && <div className="vc-checks">
      <span>连续领先 <b>{signal.lead} / {signal.required} 日</b></span>
      {signal.qualified != null && <span>连续达标 <b>{signal.qualified} / {signal.required} 日</b></span>}
      {signal.fading != null && <span>{signal.fading ? '持仓已转弱' : '未确认持仓转弱'}</span>}
    </div>}
    <div>
      <strong>{signal.kind === 'ROTATE' ? '换仓' : '保留 · ' + reason}</strong>
      <span>5 日差 {gap > 0 ? '+' : ''}{(gap * 100).toFixed(2)} 个百分点</span>
      {signal.hurdle != null && <span title="按收盘价估算的整手调仓费用含滑点，除以卖出和买入金额的较小值">
        成本门槛 {percent(signal.hurdle)}
      </span>}
    </div>
  </div>;
}

function BudgetBar({ label, value, missing }: { label: string; value?: number; missing?: string }) {
  return <div><span>{label}</span><b>{value == null ? missing : percent(value)}</b>
    {value != null && <i aria-hidden="true"><i style={{ width: percent(Math.min(1, Math.max(value, 0))) }} /></i>}
  </div>;
}

export function SignalRow({ signal, reference, last, promotion }: {
  signal: Signal; reference?: Signal; last?: boolean; promotion?: Signal;
}) {
  if (signal.kind === 'BUDGET') {
    return <div className="vc-budget">
      <div><strong>{signal.additions != null ? '新增预算' : signal.newOnly ? '新开仓' : '全部目标'} × {percent(signal.scale, 0)}</strong>
        {signal.recoveryStart && <span>{signal.recoveryStart.slice(5)} 反弹后恢复</span>}
        <span>{signal.base === signal.target ? '目标未变' :
          '少配 ' + ((signal.base - signal.target) * 100).toFixed(2) + ' 个百分点'}</span></div>
      <div className="vc-budget-bars">
        <BudgetBar label="调整前" value={signal.base} />
        <BudgetBar label="调整后" value={signal.target} />
        <BudgetBar label={(signal.nextDay?.slice(5) ?? '次日') + ' 收盘实际'} value={signal.nextExposure}
          missing={last ? '段末无次日' : '估值不足'} />
      </div>
    </div>;
  }
  if (signal.kind === 'WINNER_WAIT' || signal.kind === 'WINNER') {
    return <div className="vc-pick">
      <div><strong>{signal.name ?? signal.code}</strong><span>末位 {signal.donorName ?? signal.donor}</span>
        <em>{signal.kind === 'WINNER' ? outcome(signal, '买入') : '未加仓'}</em></div>
      <div><span>浮盈 <b className={sign(signal.gain)}>{returns(signal.gain)}</b></span>
        <span>20 日涨幅 <b>{returns(signal.momentum)}</b></span>
        <span>原目标 <b>{percent(signal.original)}</b></span></div>
      <div>{signal.kind === 'WINNER' ? '调至 ' + percent(signal.weight) + ' · 收盘预估加 ' + signal.extra + ' 股' :
        signal.reason}</div>
    </div>;
  }
  if (signal.kind === 'DURABLE_PICK' || signal.kind === 'VALUE_PICK') {
    return <div className="vc-pick">
      <div><strong>{signal.name ?? signal.code}</strong><span>第 {signal.before} → {signal.after} 名</span>
        <em>{outcome(signal, '买入')}</em></div>
      {signal.kind === 'VALUE_PICK' && <div>
        <span>市盈率 <b>{signal.pe.toFixed(2)} 倍</b></span>
        <span>{signal.industry}另 {signal.peers} 家中位数 <b>{signal.medianPe.toFixed(2)} 倍</b></span>
        <span>相对同行 <b>{returns(signal.pe / signal.medianPe - 1)}</b></span>
      </div>}
      {signal.period && <div><span>截至 {signal.period}</span><span>单季净利同比增长 <b>{signal.growing} / 3 季</b></span>
        <span>最近连续 <b>{signal.streak} 季</b></span></div>}
    </div>;
  }
  if (signal.kind === 'WAIT' || signal.kind === 'REENTER') {
    return <div className="vc-pick">
      <div><strong>{signal.name ?? signal.code}</strong><span>{signal.soldAt} 清仓</span>
        <em>{signal.kind === 'WAIT' ? '暂缓买回' : outcome(signal, '买入')}</em></div>
      <div><span>{signal.reason}</span>
        {signal.momentum != null && <span>个股 20 日 <b className={sign(signal.momentum)}>{returns(signal.momentum)}</b></span>}
        {signal.pullback != null && <span>离场后回调 <b>{returns(signal.pullback)}</b></span>}
        {signal.today != null && <span>当日 <b className={sign(signal.today)}>{returns(signal.today)}</b></span>}
      </div>
      {promotion?.kind === 'DURABLE_PICK' && <div title={'截至 ' + promotion.period}>
        <span>盈利排序 <b>第 {promotion.before} → {promotion.after} 名</b></span>
        <span>单季净利同比增长 <b>{promotion.growing} / 3 季</b></span>
        <span>最近连续 <b>{promotion.streak} 季</b></span>
      </div>}
    </div>;
  }
  if (signal.kind === 'PICK') {
    return <div className="vc-pick">
      <div><strong>{signal.name ?? signal.code}</strong>
        <span title="原策略可选名单中的名次变化">第 {signal.beforeRank} → {signal.afterRank} 名</span>
        <em>{outcome(signal, '买入')}</em>
      </div>
      {signal.earnings != null && signal.cashChange != null && <div>
        <span>净利润同比 <b className={sign(signal.earnings)}>{returns(signal.earnings)}</b></span>
        <span title="近四季经营现金流占平均资产比重，相比上一季末的变化">现金流资产比环比
          <b className={sign(signal.cashChange)}> {returns(signal.cashChange).slice(0, -1)} 个百分点</b></span>
      </div>}
      {signal.peerGrowth != null && signal.peerRise != null && <div>
        <span>同行 {signal.peers} 家</span>
        <span>盈利增长 <b>{percent(signal.peerGrowth, 1)}</b></span>
        <span>20 日上涨 <b>{percent(signal.peerRise, 1)}</b></span>
      </div>}
      {signal.inflowDays != null && signal.flowShare != null && <div>
        <span>前 5 日净流入 <b>{signal.inflowDays} 天</b></span>
        <span>净额占成交额 <b className={sign(signal.flowShare)}>{returns(signal.flowShare)}</b></span>
      </div>}
    </div>;
  }
  if ('gain' in signal) {
    return <div className="vc-pick">
      <div><strong>{signal.name ?? signal.code}</strong>
        <span>{signal.kind === 'EXTEND' ? '强势续持' : '弱势早退'}</span>
        <em>{signal.kind === 'EXTEND' ? '保留持仓目标' : outcome(signal)}</em>
      </div>
      <div><span>含费浮盈亏 <b className={sign(signal.gain)}>{returns(signal.gain)}</b></span>
        <span>个股 5 日 <b className={sign(signal.stock5)}>{returns(signal.stock5)}</b></span>
        <span>沪深 300 同期 <b className={sign(signal.index5)}>{returns(signal.index5)}</b></span>
      </div>
    </div>;
  }
  if ('candidate' in signal) {
    return <RotationRow signal={signal} />;
  }
  if (signal.kind === 'SIZE_WAIT') {
    return <div className="vc-signal">
      <span data-kind="SKIP">保留配置</span><strong>{signal.name ?? signal.code}</strong>
      <span>第 {signal.rank} 名 · 原目标 {percent(signal.original)}</span>
      <b>{skipReasons[signal.reason]}</b>
    </div>;
  }
  if (signal.kind === 'SIZE') {
    return <div className="vc-sizing">
      <strong>{signal.name ?? signal.code}</strong><span>第 {signal.rank} 名</span>
      <span>{percent(signal.original)} → <b>{percent(signal.weight)}</b></span>
      <em>{outcome(signal, '买入')}</em>
      <small>收盘估算 {signal.originalShares} → {signal.estimated} 股</small>
    </div>;
  }
  if ('beforeShares' in signal) {
    return <div className="vc-signal">
      <span data-kind={signal.kind}>{signal.kind === 'TRIM' ? '分批止盈' : '保留余仓'}</span>
      <strong>{signal.name ?? signal.code}</strong>
      <span>距峰值 {returns(-signal.retreat)} · 5 日 {signal.stock5 == null ? '数据不足' : returns(signal.stock5)}</span>
      <div className="vc-tranche">
        <span>持有 {signal.beforeShares} 股</span>
        <span>{signal.trimShares ? '计划减持 ' + signal.trimShares + ' 股' : '保留股数上限'}</span>
        {signal.kind === 'TRIM' && <em>{outcome(signal)}</em>}
        {signal.heldAfter != null && <strong title={signal.heldDay}>次日余 {signal.heldAfter} 股</strong>}
        {signal.kind === 'PROTECT' && !signal.heldDay && <span>段末无次日行情</span>}
      </div>
    </div>;
  }
  return <div className="vc-signal">
    <span data-kind={signal.kind}>{actions[signal.kind]}</span>
    <strong>{signal.name} <small>{signal.code}</small></strong>
    {'weight' in signal ? <span>{signal.kind === 'RELEASE' ? '目标仓位' : '预留现金'} {percent(signal.weight)}</span> :
      <span>距峰值 {returns(-signal.retreat)} · 5 日 {signal.stock5 == null ? '数据不足' : returns(signal.stock5)}</span>}
    {signal.kind === 'RELEASE' && <em>{outcome(signal, '买入')}</em>}
    {'limit' in signal && signal.limit != null && <div className="vc-stop">
      <span>{signal.volatility20 == null ? '缺波动数据 · 回退' : '锁定日波动 ' + percent(signal.volatility20)}</span>
      <i aria-hidden="true"><i style={{ width: Math.min(100, signal.retreat / signal.limit * 100) + '%' }} /></i>
      <span>回落线 {percent(signal.limit)}</span>
    </div>}
    {signal.kind === 'EXIT' && <b>{outcome(signal)}</b>}
    {signal.kind === 'DEFER' && reference?.kind === 'EXIT' && <b>移动止盈组 {outcome(reference)}</b>}
  </div>;
}
