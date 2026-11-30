import { useState } from 'react';
import { amount, pct } from './deskPerformance';
import { useAccountMonitors } from './accountMonitors';
import { lifecycleLabel, type PaperVersion } from './PaperLab';

export function stockExposure(book: PaperVersion['book']) {
  if (!book || !(book.equity > 0)) {
    return null;
  }
  let value = 0;
  for (const position of Object.values(book.positions)) {
    value += position.price * position.lots.reduce((sum, lot) => sum + lot[1], 0);
  }
  return value / book.equity;
}

function AccountTrend({values}:{values:{at:string;equity:number}[]}) {
  const equities=values.map(p=>p.equity), low=Math.min(...equities), high=Math.max(...equities);
  const points=equities.map((v,i)=>(1+i*66/(equities.length-1))+','+(low===high?12:22-(v-low)*20/(high-low))).join(' ');
  const label=values[0].at.slice(0,10)+' 至 '+values[values.length-1].at.slice(0,10)+' · '+values.length+' 次日末估值';
  return <svg className="qt-spark" viewBox="0 0 68 24" role="img" aria-label={label}><title>{label}</title>
    <polyline points={points} fill="none" stroke="currentColor" strokeWidth="1.6"/></svg>;
}

export function ExecutionWorkbench({ accounts, selected, loading, error, onSelect, retry }: {
  accounts: PaperVersion[]; selected?: number; loading: boolean; error: string;
  onSelect: (id: number, day?: string) => void; retry: () => void;
}) {
  const snapshots = useAccountMonitors(accounts);
  const [filter, setFilter] = useState('全部');
  const events = accounts.flatMap(v => [...(snapshots[v.id]?.recent ?? []),...(snapshots[v.id]?.signals ?? [])].map(event => ({ ...event, id: v.id })))
    .filter(e => filter === '全部' || e.action === filter).sort((a,b) => b.at.localeCompare(a.at));
  const hasFailed = accounts.some(v => snapshots[v.id] === null);
  const pending = loading || accounts.some(v => snapshots[v.id] === undefined);
  return <div className="rw-desk rw-fleet">
    <section className="rw-panel rw-records rw-accounts"><header><h4>模拟账户对照</h4><span>{accounts.length} 个独立账户 · 人民币</span></header>
      {error && <p role="alert">{error} <button onClick={retry}>重试</button></p>}
      <div className="rw-scroll"><table><thead><tr><th>策略 / 账户</th><th>近期权益</th><th>总资产</th><th>累计收益</th><th>股票仓位</th>
        <th>当日盈亏</th><th>成交</th><th>未成交</th><th>漏跑</th></tr></thead>
        <tbody>{accounts.map(v => {
          const s = snapshots[v.id], book = v.book, exposure = stockExposure(book);
          const net = book && v.spec.capital > 0 ? book.equity / v.spec.capital - 1 : null;
          const stamp = s?.at || book?.last;
          return <tr key={v.id} data-pick={selected === v.id ? 'main' : undefined} onClick={() => onSelect(v.id)}>
            <th><button aria-pressed={selected === v.id} onClick={event => { event.stopPropagation(); onSelect(v.id); }}>
              <small>#{v.id}</small><span>{v.spec.rule.name}</span></button>
              <span className="rw-account-meta"><i className="rw-state" data-running={lifecycleLabel(v) === '模拟中'}>{lifecycleLabel(v)}</i>
                <time>{stamp?.slice(5,16).replace('T',' ') || '尚无执行记录'}</time></span></th>
            <td>{s && s.trend.length>=2?<AccountTrend values={s.trend}/>:<small>观测不足</small>}</td>
            <td>{amount(book?.equity ?? null)}</td><td data-sign={Math.sign(net ?? 0)}>{pct(net)}</td>
            <td><div className="rw-exposure">{exposure == null ? '—' : (100 * exposure).toFixed(1) + '%'}
              {exposure != null && <i><b style={{width: Math.min(100,exposure*100) + '%'}}/></i>}</div></td>
            <td data-sign={Math.sign(s?.pnl ?? 0)}>{amount(s?.pnl ?? null, true)}</td><td>{s?.fills ?? '—'}</td>
            <td data-alert={!!s?.blocked}>{s?.blocked ?? '—'}</td>
            <td data-alert={!!s?.missed} title={s?.healthDay ?? '尚无到期时点'}>{s?.missed ?? '—'}
              {s?.healthDay && s.healthDay !== s.day && <small className="rw-health-date">{s.healthDay.slice(5)}</small>}</td>
          </tr>;
        })}</tbody></table></div>
      {!accounts.length && <p role="status">{loading ? '正在读取模拟账户…' : '暂无已启动的模拟账户。'}</p>}
      <footer>{hasFailed ? '部分账户日内明细读取失败，稍后自动重试。' : '盈亏和成交按行内执行日期统计，漏跑按最近到期交易日统计。'}</footer>
    </section>
    <section className="rw-panel rw-fills"><header><h4>最近执行记录</h4>
      <div className="rw-switch">{['全部','信号','成交','未成交','漏跑'].map(action => <button key={action} aria-pressed={filter === action}
        onClick={() => setFilter(action)}>{action}</button>)}</div></header>
      <div className="rw-tape">{events.slice(0,12).map((e,i) => <button key={[e.id,e.at,i].join('/')} onClick={() => onSelect(e.id,e.at.slice(0,10))}>
        <span><time>{e.at.slice(5,16).replace('T',' ')}</time><small>账户 #{e.id} ↗</small></span>
        <b><i data-action={e.action}>{e.action}</i>{e.side === 'BUY' ? '买入 ' : e.side === 'SELL' ? '卖出 ' : ''}{e.name}
          {e.quantity != null && ' · ' + e.quantity + ' 股'}</b><span>{e.reason}</span></button>)}</div>
      {!events.length && <p role="status">{pending ? '正在读取执行记录…' : hasFailed ? '已读取的账户中暂无匹配记录。' : '当前记录中没有' + (filter === '全部' ? '信号、成交、未成交或漏跑' : filter) + '。'}</p>}
    </section>
  </div>;
}
