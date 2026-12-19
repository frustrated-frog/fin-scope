import { Signed } from './DecayBreakdown';
import { amount, phaseKeys, phases, type Report } from './decayModel';
import type { CashReplay } from './decayExperimentModel';

const legs = [['strategy', '主策略'], ['control', '对照']] as const;

function Replay({ item, phase }: { item: CashReplay; phase: string }) {
  const changed = legs.some(([key]) => item[key].fillDays.length);
  const orders = legs.some(([key]) => item[key].orderDays.length);
  return <>
    <div className="dx-title">
      <strong>{phase} · 固定原目标的独立权益回放</strong>
      <span>{item.base} 至 {item.end}　每组 {amount.format(item.capital)} 元</span>
      <b className={changed || orders ? 'dc-warning' : 'dx-focus'}>
        {changed ? '后续整手成交发生变化' : orders ? '委托发生变化，成交相同' : '后续整手委托与成交相同'}
      </b>
    </div>
    <div className="dc-scroll">
      <table aria-label="原始与修正权益对照">
        <thead><tr><th>账户</th><th>原收益</th><th>修正收益</th><th>权益差/元</th><th>其中分红/元</th>
          <th>其他影响/元</th><th>成交笔数 前 → 后</th><th>税费/元 前 → 后</th><th>成交变化日</th></tr></thead>
        <tbody>{legs.map(([key, title]) => {
          const leg = item[key];
          return <tr key={key}>
            <th scope="row">{title}</th>
            <td><Signed n={leg.original} unit="%" /></td><td><Signed n={leg.revised} unit="%" /></td>
            <td><Signed n={leg.delta} unit="cash" /></td>
            <td><Signed n={leg.income.reduce((sum, e) => sum + e.amount, 0)} unit="cash" /></td>
            <td><Signed n={leg.other} unit="cash" /></td>
            <td>{leg.fills.join(' → ')}</td><td>{leg.fees.map(n => amount.format(n)).join(' → ')}</td>
            <td>{leg.fillDays.length}</td>
          </tr>;
        })}</tbody>
      </table>
    </div>
    <details className="dx-notes">
      <summary>分红明细与核验口径　原研究保留待核状态</summary>
      {legs.map(([key, title]) => {
        const leg = item[key];
        return <p key={key}>{title}　{leg.income.map(e => `${e.day}　${e.code}　${amount.format(e.amount)} 元`).join('、') || '无现金分红'}
          {!!leg.orderDays.length && <>　委托变化日 {leg.orderDays.join('、')}</>}
          {!!leg.fillDays.length && <>　成交变化日 {leg.fillDays.join('、')}</>}</p>;
      })}
      <p>沿用原版每日目标，按修正后的现金和持仓重新计算整手委托。未重选股票，无法推断重新决策后的结果。
        回放于 {item.createdAt.slice(0, 16).replace('T', ' ')}，未回写原账户。</p>
    </details>
  </>;
}

export function DecayCashReplay({ data }: { data: Report }) {
  return <>{phaseKeys.map(phase => {
    const value = data[phase];
    const item = 'reason' in value ? value.cashReplay : null;
    if (!item) {
      return null;
    }
    return <section key={phase} className="dx-panel" aria-label={phases[phase] + '独立权益回放'}>
      {'reason' in item ? <p className="dc-warning">{item.reason}</p> : <Replay item={item} phase={phases[phase]} />}
    </section>;
  })}</>;
}
