import type { TrialSource } from './TradeReview';
import './StageAttribution.css';

type Phase = 'development' | 'holdout';
type Parts = { entry: number; holding: number; exit: number; cost: number; net: number };
type Observation = { count: number; mean: number | null };
type Leg = Parts & {
  closed: number; openPositions: number; openNet: number;
  commission: number | null; tax: number | null; slippage: number | null;
  entryNext: Observation; exitThree: Observation;
};
type Analysis = {
  start: string; end: string; days: number; capital: number;
  strategy: Leg; control: Leg; difference: Parts;
  stocks: (Parts & { code: string; strategy: number; control: number })[];
  remaining: number; other: Parts;
  focus: { stage: string; amount: number; drivers: { code: string; amount: number }[] } | null;
};
export type StageReport = Analysis | { reason: string };
const labels = { development: '开发段', holdout: '留出段' };
const stages = [['entry', '建仓日'], ['holding', '持有期'], ['exit', '清仓日'], ['cost', '税费影响'], ['net', '扣费净额']] as const;
const money = new Intl.NumberFormat('zh-CN', {
  minimumFractionDigits: 2, maximumFractionDigits: 2, signDisplay: 'exceptZero',
});

function amount(value: number) {
  return <span className={value > 0 ? 'positive' : value < 0 ? 'negative' : undefined}>{money.format(value)}</span>;
}

function observation({ mean, count }: Observation) {
  return mean == null ? '无完整样本' : <>{amount(mean * 100)}% · {count} 笔</>;
}

function StockRow({ label, parts, title }: { label: string; parts: Parts; title?: string }) {
  return <tr title={title}><th scope="row">{label}</th>
    {stages.map(([field]) => <td key={field}>{amount(parts[field])}</td>)}
  </tr>;
}

function TimingAndCosts({ data, live }: { data: Analysis; live: boolean }) {
  return <details>
    <summary>{live ? '查看税费与未平仓损益' : '查看入场和清仓后的价格变化、税费与未平仓损益'}</summary>
    <table aria-label="费用与持仓观察">
      <thead><tr><th>账本 / 元</th><th>佣金</th><th>印花税</th><th>滑点成本</th><th>清仓 / 在仓</th><th>在仓净额</th>
        {!live && <><th>建仓至次日开盘</th><th>清仓至第 3 日收盘</th></>}
      </tr></thead>
      <tbody>{([['策略', data.strategy], ['对照', data.control]] as const).map(([label, leg]) =>
        <tr key={label}><th scope="row">{label}</th>
          {[leg.commission, leg.tax, leg.slippage].map((item, i) =>
            <td key={i}>{item == null ? '缺成交明细' : item.toFixed(2)}</td>)}
          <td>{leg.closed} / {leg.openPositions}</td><td>{amount(leg.openNet)}</td>
          {!live && <><td>{observation(leg.entryNext)}</td><td>{observation(leg.exitThree)}</td></>}
        </tr>)}</tbody>
    </table>
    <p>滑点已经计入成交价，在仓净额已经计入扣费净额。
      {!live && '价格变化以当日复权开盘为起点，只对本段内有完整观察的交易等权平均，不计入盈亏。'}</p>
  </details>;
}

export function StageAttribution({ history, forward, phase, onPhase, source, onForward, original, names }: {
  history: StageReport; forward?: StageReport; phase: Phase; onPhase: (value: Phase) => void;
  source: TrialSource; onForward: () => void; original: 'minute' | 'daily'; names: Record<string, string>;
}) {
  const live = source === 'forward';
  const data = live ? forward ?? { reason: '缺少配对模拟账本' } : history;
  const label = live ? '配对模拟' : labels[phase] + (source === 'minute' ? ' · 开盘五分钟回测' : ' · 日线开盘近似回测');
  return <section className="dr-stage" aria-label="交易阶段归因">
    <header><h4>交易阶段归因</h4>
      <div className="dr-phase" role="group" aria-label="阶段归因区间">
        {(['development', 'holdout'] as const).map(key => <button key={key} type="button"
          aria-pressed={source === original && phase === key} onClick={() => onPhase(key)}>{labels[key]}</button>)}
        {forward && <button type="button" aria-pressed={live} onClick={onForward}>配对模拟</button>}
      </div>
    </header>
    {!live && source !== original ? <p role="status">{label} · 此复验没有配对归因。选择上方开发段或留出段可返回原研究。</p> :
      'reason' in data ? <p role="status">{label} · 暂缺拆分，{data.reason}</p> : <>
      <div className="dr-stage-summary">
        <span>{label} · {data.start} 至 {data.end} · {data.days} 个收盘日 · 本金 {data.capital.toLocaleString('zh-CN')} 元</span>
        <strong>策略减对照 {amount(data.difference.net)} 元</strong>
      </div>
      <div className="dr-stage-split">
        <table aria-label="各阶段损益核对">
          <thead><tr><th>阶段 / 元</th><th>策略</th><th>对照</th><th>差额</th></tr></thead>
          <tbody>{stages.map(([field, label]) => <tr key={field} data-total={field === 'net'}>
            <th scope="row">{label}</th>
            {[data.strategy, data.control, data.difference].map((parts, i) => <td key={i}>{amount(parts[field])}</td>)}
          </tr>)}</tbody>
        </table>
        <table aria-label="逐股阶段差额">
          <thead><tr><th>证券 / 元</th><th>建仓日</th><th>持有期</th><th>清仓日</th><th>税费</th><th>净差额</th></tr></thead>
          <tbody>{data.stocks.map(row => <StockRow key={row.code} parts={row}
            label={[names[row.code], row.code].filter(Boolean).join(' ')}
            title={'策略净额 ' + money.format(row.strategy) + ' 元 · 对照净额 ' + money.format(row.control) + ' 元'} />)}
            {!!data.remaining && <StockRow label={'其余 ' + data.remaining + ' 只'} parts={data.other} />}
            {!data.stocks.length && <tr><td colSpan={6}>两组均无持仓或成交</td></tr>}
          </tbody>
        </table>
      </div>
      {data.focus && <p><b>最大负贡献 · {data.focus.stage} {amount(data.focus.amount)} 元</b>
        {'　'}{data.focus.drivers.map(({ code, amount: gap }) =>
          <span className="dr-stage-stock" key={code}>{code} {amount(gap)}</span>)}</p>}
      <p>按实际持仓逐日核对。建仓日从成交算至收盘，清仓日从前收盘算至卖出，其余持有日含加减仓和分红。
        税费单列，阶段差额不能单独证明买卖时机优劣。</p>
      <TimingAndCosts data={data} live={live} />
    </>}
  </section>;
}
