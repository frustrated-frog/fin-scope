import { useState } from 'react';
import { cash, rate, type CostExperiment, type CostRow, type Costs } from './personalResearchTypes';

const labels = { ENTRY: '建仓', ADD: '加仓', TRIM: '部分减仓', EXIT: '清仓' };
const signedCash = (n: number) => (n > 0 ? '+' : '') + cash(n);
const points = (n: number) => (n > 0 ? '+' : '') + (100 * n).toFixed(n !== 0 && Math.abs(n) < .0001 ? 4 : 2);
const color = (v: number) => v === 0 ? '' : v > 0 ? 'positive' : 'negative';
type Names = Record<string, string>;
type Arm = { label: string; costs: Costs };

export function CostEffect({ result, forward = false }: {result: CostExperiment; forward?: boolean}) {
  return <section className="pr-effect" aria-label="小额调仓影响">
    <div className="pr-line"><strong>相对原主策略</strong>
      <span>略过 {result.retained} / {result.reviewed} 次调仓</span>
      <span>成交笔数差 {result.fills > 0 ? '+' : ''}{result.fills}</span>
      <span>双边成交额差 {signedCash(result.turnover)} 元</span>
    </div>
    <div className="pr-metrics">
      <div>税费节省 / 元<b className={color(result.saved)}>{signedCash(result.saved)}</b></div>
      <div>持仓等其他影响 / 元<b className={color(result.other)}>{signedCash(result.other)}</b></div>
      <div>{forward ? '本期扣费盈亏差' : '扣费后权益差'} / 元<b className={color(result.net)}>{signedCash(result.net)}</b></div>
      <div>平均仓位差 / 百分点<b>{points(result.exposure)}</b></div>
      <div>最大回撤差 / 百分点<b className={color(result.drawdown)}>{points(result.drawdown)}</b></div>
    </div>
    <p>税费节省与其他影响合计为扣费盈亏差。两组独立持仓，后续目标可能不同。回撤差为负表示回撤缩小。</p>
  </section>;
}

function Figures({ label, record }: {label: string; record: CostRow}) {
  return <tr><th scope="row">{label}</th><td>{record.fills}</td><td>{record.minimum}</td><td>{record.micro}</td>
    <td>{cash(record.amount)}</td><td>{cash(record.commission)}</td><td>{cash(record.tax)}</td>
    <td>{cash(record.fees)}</td><td>{record.rate == null ? '无成交' : rate(record.rate)}</td>
    <td>{cash(record.premium)}</td><td>{cash(record.slippage)}</td></tr>;
}

function Breakdown({ arm, expanded }: {arm: Arm; expanded: boolean}) {
  const { costs, label } = arm;
  if ('reason' in costs) {
    return <tbody><tr><th>{label}</th><td colSpan={10}>{costs.reason}</td></tr></tbody>;
  }
  return <tbody>
    <Figures label={label} record={costs.total} />
    {expanded && (Object.keys(labels) as (keyof typeof labels)[]).map(key =>
      <Figures key={key} label={labels[key]} record={costs.groups[key]} />)}
  </tbody>;
}

function Peak({ arm, names }: {arm: Arm; names: Names}) {
  if ('reason' in arm.costs) {
    return null;
  }
  const c = arm.costs.concentration;
  if (!c) {
    return <small>{arm.label} · 缺完整逐日收盘市值</small>;
  }
  return <span>{arm.label} · 日均 {rate(c.mean)} · 峰值 {rate(c.peak)}
    {c.code && <small>（{c.day} · {names[c.code]} {c.code}）</small>}</span>;
}

export function PersonalCosts({ title, primary, peer, names }: {
  title: string; primary: Arm; peer?: Arm; names: Names;
}) {
  const [expanded, toggle] = useState(false);
  const arms = peer ? [primary, peer] : [primary];
  const threshold = arms.find(a => 'total' in a.costs)?.costs;
  return <section className="pr-box pr-costs" aria-label="成交成本拆分">
    <div className="pr-line">
      <strong>{title} · 成交成本 / 元</strong>
      {threshold && 'total' in threshold && <small>微调指佣金占成交额至少 {rate(threshold.microRate)} 的加仓或部分减仓</small>}
      <button type="button" aria-expanded={expanded} onClick={() => toggle(!expanded)}>
        {expanded ? '收起分类' : '按建仓、加减仓和清仓展开'}
      </button>
    </div>
    <div className="pr-scroll"><table className="pr-fees" aria-label="成交税费与滑点">
      <thead><tr><th>分组</th><th>成交笔数</th><th>最低佣金笔数</th><th>微调笔数</th><th>成交额</th>
        <th>佣金</th><th>印花税</th><th>合计税费</th><th>税费率</th><th>最低佣金多付</th><th>滑点</th></tr></thead>
      {arms.map(arm => <Breakdown key={arm.label} arm={arm} expanded={expanded} />)}
    </table></div>
    <p>税费率按双边成交额计算。佣金由税费减去印花税还原，逐笔取整可能相差一分。最低佣金多付金额相对比例计费估算，已含在税费内。滑点已计入成交价。</p>
    <div className="pr-line"><strong>收盘最大单股权重</strong>
      {arms.map(arm => <Peak key={arm.label} arm={arm} names={names} />)}
    </div>
  </section>;
}

export function CostDecisions({ result, names }: {result: CostExperiment; names: Names}) {
  const [skipped, filter] = useState(false);
  const live = 'repeated' in result;
  const rows = result.decisions.filter(d => !skipped || d.retained);
  return <section className="pr-box pr-costs" aria-label="开盘调仓判断">
    <div className="pr-line"><strong>开盘调仓判断</strong>
      <small>{live ? '两组成交按当日净股数计算，买入为正，卖出为负。再次触发指上一交易日略过同方向调仓。'
        : '根据开盘价和整手目标判断。保留原计划的委托仍需撮合，实际成交见交易复盘。'}</small>
      <div className="dr-phase">
        <button type="button" aria-pressed={!skipped} onClick={() => filter(false)}>全部 {result.reviewed}</button>
        <button type="button" aria-pressed={skipped} onClick={() => filter(true)}>仅略过 {result.retained}</button>
      </div>
    </div>
    {rows.length ? <div className="pr-scroll"><table aria-label="小额调仓逐笔判断">
      <thead><tr><th>交易日</th><th>证券</th><th>方向</th><th>原持有 / 股</th><th>拟调 / 股</th>
        <th>开盘 / 元</th><th>预计成交 / 元</th>{live && <><th>实验成交 / 股</th><th>原规则成交 / 股</th></>}<th>执行判断</th></tr></thead>
      <tbody>{rows.map(d => <tr key={d.day + d.code}>
        <th>{d.day}</th><td>{names[d.code]} {d.code}</td><td>{labels[d.side]}</td><td>{d.before}</td>
        <td>{d.planned}</td><td>{cash(d.opening)}</td><td>{cash(d.amount)}</td>
        {live && <><td>{d.filled}</td><td>{d.controlFilled}</td></>}
        <td className={d.retained ? 'pr-skipped' : ''}>{d.reason}{d.repeated && ' · 再次触发'}</td>
      </tr>)}</tbody>
    </table></div> : <p>{skipped ? '本段没有略过调仓。' : '本段没有可核验的加仓或部分减仓。'}</p>}
  </section>;
}
