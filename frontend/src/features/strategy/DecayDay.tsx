import { useState } from 'react';
import { TerminalSeries } from './TerminalSeries';
import { Signed } from './DecayBreakdown';
import {
  amount, available, intervalKeys, intervals, matches, parts, phaseKeys, phases, points, signed, views,
  type Change, type Day, type Phase, type Report, type Stock, type View,
} from './decayModel';

function RowLabel({ stock }: { stock: Stock }) {
  const label = stock.stage === 'buy' ? (stock.new ? '新开' : '加仓') : stock.stage === 'carry' ? '续持' : '卖出';
  return <th scope="row">{stock.code} <span>{label}{stock.holdingDay && ' · 第' + stock.holdingDay + '日'}</span></th>;
}

function Stocks({ row, view }: { row: Day; view: View }) {
  if (view.kind === 'entries') {
    return <table aria-label="新开仓观察明细">
      <thead><tr><th>证券</th><th>次日开盘日期</th><th>前收至开盘</th><th>开盘至收盘</th><th>至次开</th></tr></thead>
      <tbody>{row.stocks.filter(s => s.new).map(stock => {
        const item = stock.observation;
        return <tr key={stock.code}><RowLabel stock={stock} />
          {item && !('reason' in item) ? <>
            <td>{item.nextDay}</td>
            {intervalKeys.map(k => <td key={k} data-active={k === view.interval}><Signed n={item[k]} /></td>)}
          </> : <td colSpan={4}>{item?.reason ?? '无完整行情'}</td>}
        </tr>;
      })}</tbody>
    </table>;
  }
  if (!row.stocks.length) {
    return <p className="dc-notes">当日未持股且无成交，日超额来自现金与指数的收益差。</p>;
  }
  const stocks = row.stocks.slice().sort((a, b) =>
    Number(matches(b, view)) - Number(matches(a, view)) || Math.abs(b.edge) - Math.abs(a.edge));
  return <table aria-label="当日个股贡献明细">
    <thead><tr><th>证券 / 阶段</th><th>股数</th><th>基数</th><th>毛损益</th><th>相对指数</th><th>税费</th><th>滑点</th></tr></thead>
    <tbody>{stocks.map(stock => <tr key={stock.code + stock.stage} data-active={matches(stock, view)}>
      <RowLabel stock={stock} /><td>{stock.shares}</td>
      <td title={stock.executionOpen == null ? '保留股数按前收盘计价' : '开盘参考价 ' + stock.executionOpen + ' 元'}>
        {amount.format(stock.basis)}</td>
      <td><Signed n={stock.gross} unit="cash" />
        {stock.income > 0 && <small>含股息 {amount.format(stock.income)}</small>}</td>
      <td title={'同期指数 ' + signed(stock.reference, 100) + '%'}><Signed n={stock.edge} unit="cash" /></td>
      <td><Signed n={-stock.fees} unit="cash" /></td>
      <td><Signed n={stock.slippage} unit="cash" /></td>
    </tr>)}</tbody>
  </table>;
}

function DayDetails({ row, view }: { row: Day; view: View }) {
  const market = row.market;
  const focused = view.kind === 'parts' && view.axis && view.focus;
  const amountOf = focused ? row.stocks.filter(s => matches(s, view)).reduce((sum, s) => sum + s.edge, 0)
    : view.kind === 'parts' && view.part !== 'excess' ? row.parts[view.part] : null;
  const entry = view.kind === 'entries';
  return <>
    <div className="dc-readout">
      <div>权益 {amount.format(row.opening)} → {amount.format(row.closing)} 元
        <span>成交 {row.fills} 笔 · 未成交 {row.missed} 笔</span></div>
      <div>扣费 <Signed n={row.net} unit="cash" />　指数折算 <Signed n={row.index} unit="cash" />
        {'　超额 '}<Signed n={row.excess} unit="cash" />
        {view.kind === 'parts' && amountOf != null && <span>{focused || parts[view.part]} <Signed n={amountOf} unit="cash" /> 元</span>}
      </div>
    </div>
    <div className="dc-market">
      {row.signal} 收盘 · {market.trend} / {market.rotation}{market.reconstructed && ' · 事后补建'}
      {market.reason && <small>{market.reason}</small>}
      {view.kind === 'trend' && !market.reason && <small>{market.trendReason ||
        <>指数近 20 日 <Signed n={market.index20} unit="%" /> · 上涨占比 {market.breadth == null ?
          '资料不足' : (market.breadth * 100).toFixed(1) + '%'}</>}</small>}
      {view.kind === 'rotation' && !market.reason &&
        <small>{market.rotationReason || (market.entered?.length ? '新进前五　' + market.entered.join('、') : '前五无新进')}</small>}
    </div>
    <div className="dc-scroll" key={row.day}><Stocks row={row} view={view} /></div>
    {entry ? <p className="dc-caption">相对同期指数，单位为基点。缺少次开时保留实际开仓，不纳入均值。</p> :
      !!row.stocks.length && <p className="dc-caption">金额单位为元。相对指数已扣除同期市场变动，税费、滑点另列。</p>}
  </>;
}

export function DecayDay({ data, view, change, phase, choose }: {
  data: Report; view: View; change?: Change; phase: Phase; choose: (value: Phase) => void;
}) {
  const [position, pick] = useState<{ scope: string; day: string }>();
  const scope = JSON.stringify([phase, view]);
  const sample = available(data[phase]);
  if (view.kind === 'stress' && (!change || 'reason' in change.sensitivity)) {
    return <div className="dc-notes" role="status">未剔除任何交易日。可切换至交易与成本，逐日核对实际成交。</div>;
  }
  const series = sample ? points(sample, phase, view, change) : [];
  const locate = (lowest: boolean) => series.reduce((best, p, i) => {
    const v = series[best].value;
    return p.value != null && (v == null || (lowest ? p.value < v : p.value > v)) ? i : best;
  }, 0);
  const selected = position?.scope === scope ? series.findIndex(v => v.row.day === position.day) : -1;
  const index = selected >= 0 ? selected : locate(true);
  const item = series[index];
  function jump(i: number) {
    if (i !== index && series[i]) {
      pick({ scope, day: series[i].row.day });
    }
  }
  const name = view.kind === 'parts' ? parts[view.part] + (view.axis && view.focus ? ' · ' + view.focus : '')
    : view.kind === 'entries' ? intervals[view.interval]
    : view.kind === 'stress' ? '剔除区间日超额' : (view.label ?? '全段') + ' · 日超额';
  const valid = series.some(v => v.value != null);
  return <div className="dc-daily">
    <div className="dc-toolbar">
      <div className="dr-phase" role="group" aria-label="明细阶段">
        {phaseKeys.map(p => <button type="button" key={p} aria-pressed={phase === p}
          disabled={!available(data[p])} onClick={() => choose(p)}>{phases[p]}</button>)}
      </div>
      {item && <>
        <select aria-label="核对收益日" value={index} onChange={e => jump(Number(e.target.value))}>
          {series.map(({ row }, i) => <option value={i} key={row.day}>{row.day}</option>)}
        </select>
        <button type="button" disabled={!valid} onClick={() => jump(locate(true))}>最低日</button>
        <button type="button" disabled={!valid} onClick={() => jump(locate(false))}>最高日</button>
      </>}
    </div>
    {!item ? <p className="dc-notes" role="status">{phases[phase]}在「{name}」下无对应日期。</p> : <>
      {valid ? <TerminalSeries title={name + ' / 基点'} labels={series.map(p => p.row.day)}
        lines={[{ name: views[view.kind], color: 'var(--st-cyan)', signedColumns: true, values: series.map(p => p.value) }]}
        selected={index} onPick={jump} format={n => signed(n, 10000)} columns height={148} />
        : <p className="dc-notes">没有完整的新开仓观察，以下仅列原始成交。</p>}
      <DayDetails row={item.row} view={view} />
    </>}
  </div>;
}
