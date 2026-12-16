import { useEffect, useState } from 'react';
import { useAnalysis, type Context } from './analysis';
import { clock, minute, pct, sign, slot } from './live';

const states = {
  EXTENDED: '持续强化', RESTARTED: '二次启动', FADED: '延续后回吐', BRIEF: '短暂脉冲',
  REVERSED: '反向变化', PENDING: '尚待验证', LATE: '尾盘不足', INCOMPLETE: '缺少行情',
};
type State = keyof typeof states;
type Outcome = { move: number; excess: number | null } | null;
type Track = {
  minute: number; code: string; name: string; phase: string; move: number; state: State;
  five: Outcome; fifteen: Outcome; close: Outcome;
};
type Page = { page: number; pages: number; total: number; rows: Track[]; counts: Partial<Record<State, number>>; phases: string[] };

function Result({ value, target, end }: { value: Outcome; target: number; end: number }) {
  if (!value) {
    return <td><small>{target > 240 ? '时长不足' : target > end ? '待到时' : '缺行情'}</small></td>;
  }
  return <td>
    <span className={sign(value.move)}>{pct(value.move)}</span>
    <span className={'ml-excess ' + sign(value.excess)}>{pct(value.excess, '')}</span>
  </td>;
}

export function TrackingView(props: Context) {
  const [text, setText] = useState('');
  const [query, setQuery] = useState('');
  const [phase, setPhase] = useState('');
  const [state, setState] = useState('');
  const [page, setPage] = useState(1);
  useEffect(() => {
    if (text.trim() === query) {
      return;
    }
    const timer = window.setTimeout(() => { setQuery(text.trim()); setPage(1); }, 180);
    return () => window.clearTimeout(timer);
  }, [query, text]);
  const { panel, open } = props;
  const extra = new URLSearchParams({ phase, query, page: String(page) });
  if (state) {
    extra.set('state', state);
  }
  const { value, pending } = useAnalysis<Page>(props, 'tracking', '&' + extra);
  const end = slot(minute(panel.asOf!));
  const total = value && Object.values(value.counts).reduce((sum, n) => sum + n, 0);
  return <section className="ml-table ml-analysis">
    <header><h3>首次触发与后续表现</h3><small>{panel.span} 分钟窗口 · 点击回到触发时刻</small>
      <input type="search" placeholder="名称 / 代码" maxLength={64} aria-label="搜索追踪标的"
        value={text} onChange={e => setText(e.target.value)} />
      <select aria-label="异动类型" value={phase} onChange={e => { setPhase(e.target.value); setPage(1); }}>
        <option value="">全部类型</option>
        {Array.from(new Set([...(value?.phases ?? []), phase])).filter(Boolean).map(p => <option key={p}>{p}</option>)}
      </select>
    </header>
    <nav className="ml-counts" aria-label="后续形态">
      <button aria-pressed={!state} onClick={() => { setState(''); setPage(1); }}>全部 {total}</button>
      {Object.entries(states).map(([key, label]) =>
        <button key={key} aria-pressed={key === state} onClick={() => { setState(key); setPage(1); }}>
          {label} {value ? value.counts[key as State] || 0 : '…'}</button>)}
    </nav>
    {!value ? pending : <>
      <div className="ml-scroll" key={page}>
        <table aria-label="异动后续表现"><thead><tr>
          <th>触发时间</th><th>标的</th><th>异动</th><th>触发涨跌</th>
          {['+5 分钟', '+15 分钟', '至收盘'].map(s => <th key={s}>{s} <span className="ml-excess">超额 pp</span></th>)}
          <th>15 分钟形态</th>
        </tr></thead><tbody>
          {value.rows.map(r => <tr key={r.code + r.minute} onClick={() => open(r.code, r.minute)}>
            <th><button aria-label={clock(r.minute) + ' ' + r.name + ' 回看'}>{clock(r.minute)}</button></th>
            <td>{r.name} <button className="ml-track-news" aria-label={clock(r.minute) + ' ' + r.name + ' 近30分钟消息'}
              onClick={e => { e.stopPropagation(); props.inspect({ code: r.code, name: r.name, minute: r.minute }); }}>查消息</button></td>
            <td>{r.phase}</td><td className={sign(r.move)}>{pct(r.move)}</td>
            <Result value={r.five} target={slot(r.minute) + 5} end={end} />
            <Result value={r.fifteen} target={slot(r.minute) + 15} end={end} />
            <Result value={r.close} target={r.minute === 900 ? 241 : 240} end={end} />
            <td>{r.state === 'FADED' ? (r.move < 0 ? '下探回升' : '冲高回落') : states[r.state]}</td>
          </tr>)}
        </tbody></table>
        {!value.rows.length && <p className="ml-empty">截至 {panel.asOf} 没有符合条件的异动。</p>}
      </div>
      <footer className="ml-pages">
        <span>从触发价起算，按交易分钟跳过午休。超额为同期涨跌减沪深 300，形态只看前 15 分钟。</span>
        <span>共 {value.total} 条</span>
        <button disabled={value.page <= 1} onClick={() => setPage(value.page - 1)}>上一页</button>
        {value.page} / {value.pages}
        <button disabled={value.page >= value.pages} onClick={() => setPage(value.page + 1)}>下一页</button>
      </footer>
    </>}
  </section>;
}
