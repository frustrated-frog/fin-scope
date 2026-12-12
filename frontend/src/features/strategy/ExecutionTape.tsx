import { useState } from 'react';
import { namedRationale, type ClassicTrade } from './ClassicStrategies';
import './ExecutionTape.css';

interface Props {
  events: ClassicTrade[];
  onInspect?: (at:string)=>void;
  onReplay?: (at: string) => void;
  name: (code: string) => string;
}

function sideLabel(side: string) {
  return side === 'BUY' ? '买入' : side === 'SELL' ? '卖出' : '调仓';
}

export function ExecutionTape({ events, name, onReplay, onInspect }: Props) {
  const [filter, setFilter] = useState('');
  const [selected, setSelected] = useState<number>();
  const rows = events.map((event, index) => ({ event, index })).reverse();
  const visible = rows.filter(({ event }) => !filter || event.action === filter);
  const current = visible.find(row => row.index === selected) ?? visible[0];
  const event = current?.event;
  return <section className="execution-tape" aria-label="信号与执行流水">
    <header><h5>信号与执行流水</h5><label>状态 <select value={filter} onChange={e => setFilter(e.target.value)}>
      <option value="">全部</option>{[...new Set(events.map(e => e.action))].map(action => <option key={action}>{action}</option>)}
    </select></label></header>
    <div className="tape-scroll">{visible.map(({ event: e, index }) => <button type="button" key={index}
      aria-pressed={index === current?.index} onClick={() => {setSelected(index);onInspect?.(e.at);}}>
      <time title={e.at}>{e.at.slice(5,10)} {e.at.slice(11,16)}</time>
      <b>{name(e.code)}</b><span>{sideLabel(e.side)}</span><em data-fill={e.action === '成交'}>{e.action}</em>
    </button>)}</div>
    {event ? <div className="tape-evidence"><strong>{sideLabel(event.side)} {name(event.code)} · {event.action}</strong>
      <p>{event.reason}</p>{event.signalReason && event.signalReason !== event.reason && <p>{namedRationale(event.signalReason,name)}</p>}<small>{event.action === '未提交' ? '下单前检查' : '信号可用 ' + (event.available?.slice(5,19).replace('T',' ') || '未记录') + ' · 执行检查'} {event.at.slice(11,19)}</small>
      {event.action === '成交' && <p>{event.quantity ?? '—'} 股 × ¥ {event.price ?? '—'} · 费用 ¥ {event.fee?.toFixed(2) ?? '—'}</p>}
      {onReplay && <button className="tape-replay" type="button" onClick={() => onReplay(event.at)}>查看此刻的决策依据 ↗</button>}
    </div> : <p>所选范围没有对应的信号或成交记录。</p>}
  </section>;
}
