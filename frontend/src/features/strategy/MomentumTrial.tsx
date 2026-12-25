import { useEffect, useRef, useState } from 'react';
import { api } from '../../shared/api/client';
import { MomentumSelection, type SelectionPeriod } from './MomentumSelection';
import './MomentumTrial.css';

const labels = {
  original: '原规则', hold: '最短持有两日', early: '亏损提前退出', lock: '当日禁止买回', both: '两项同时启用',
};
type Arm = keyof typeof labels;
type Order = { at: string; code: string; side: 'BUY' | 'SELL'; price: number; quantity: number; fee: number; early: boolean };
type Book = {
  opening: number; closing: number; net: number; pnl: number; fees: number; beforeFees: number;
  drawdown: number; fills: number; earlySells: number; repurchases: number; trades: Order[];
  stocks: Record<string, number>; openingMarks: Record<string, number>; closingMarks: Record<string, number>;
};
type Period = {
  first: string; after: string | null; end: string; benchmark: number; observed: number; expected: number;
  partial: number; missingCloses: string[]; missingDays: string[]; arms: Record<Arm, Book>;
};
export type MomentumReport<P = Period> = {
  version: number; symbols: number; capital: number; createdAt: string; fingerprint: string;
  history: P[]; schedule: string[]; observation: { elapsed?: number; reason?: string; periods: P[] };
};
type Report = MomentumReport<Period | SelectionPeriod>;
type Mode = 'momentumTrial' | 'momentumSelection';
type Source = { version: number; day: string };
const cash = (n: number) => n.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const tone = (n: number) => n > 0 ? 'positive' : n < 0 ? 'negative' : '';

function Signed({ value, rate = false }: { value: number; rate?: boolean }) {
  const n = Number((rate ? value * 100 : value).toFixed(2)) || 0;
  return <span className={tone(n)}>{n > 0 ? '+' : ''}{cash(n)}{rate ? '%' : ''}</span>;
}

function Transactions({ code, book, label }: { code: string; book: Book; label: string }) {
  const trades = book.trades.filter(trade => trade.code === code);
  return <div>
    <div className="mt-marks"><strong>{label}</strong>
      <span>市值 {cash(book.openingMarks[code] ?? 0)} → {cash(book.closingMarks[code] ?? 0)} 元</span>
    </div>
    {trades.length ? <div className="mt-scroll">
      <table aria-label={label + code + '成交'}>
        <thead><tr><th>时间</th><th>方向</th><th>股数</th><th>价格／元</th><th>费用／元</th></tr></thead>
        <tbody>{trades.map((trade, i) => <tr key={i}>
          <td>{trade.at.slice(5, 16).replace('T', ' ')}</td>
          <td>{trade.early ? '提前卖' : trade.side === 'BUY' ? '买' : '卖'}</td>
          <td>{trade.quantity}</td><td>{trade.price.toFixed(4)}</td><td>{cash(trade.fee)}</td>
        </tr>)}</tbody>
      </table>
    </div> : <p>区间内无成交</p>}
  </div>;
}

function Attribution({ period, arm }: { period: Period; arm: Arm }) {
  const [selected, select] = useState('');
  const a = period.arms[arm];
  const b = period.arms.hold;
  const codes = new Set([...Object.keys(a.stocks), ...Object.keys(b.stocks)]);
  const rows = Array.from(codes, code => ({
    code, left: a.stocks[code] ?? 0, right: b.stocks[code] ?? 0,
    gap: (a.stocks[code] ?? 0) - (b.stocks[code] ?? 0),
  })).sort((x, y) => Math.abs(y.gap) - Math.abs(x.gap));
  const stock = rows.find(row => row.code === selected) ?? rows[0];
  return <>
    <div className="mt-bridge">
      <strong>{labels[arm]} − {labels.hold}</strong>
      <span>扣费前差额 <Signed value={a.beforeFees - b.beforeFees} /></span>
      <span>费用节省 <Signed value={b.fees - a.fees} /></span>
      <span>净损益差 <Signed value={a.pnl - b.pnl} /> 元</span>
    </div>
    {stock ? <div className="mt-detail">
      <div>
        <div className="mt-marks"><strong>个股净损益／元</strong><span>按差额绝对值排序</span></div>
        <div className="mt-scroll">
          <table aria-label="个股净损益差">
            <thead><tr><th>证券</th><th>所选组</th><th>对照组</th><th>差额</th></tr></thead>
            <tbody>{rows.map(row => <tr key={row.code} data-active={row === stock}>
              <th scope="row"><button aria-pressed={row === stock} onClick={() => select(row.code)}>{row.code}</button></th>
              <td><Signed value={row.left} /></td><td><Signed value={row.right} /></td><td><Signed value={row.gap} /></td>
            </tr>)}</tbody>
          </table>
        </div>
      </div>
      <div>
        <div className="mt-marks"><strong>{stock.code} · 逐笔模拟成交</strong>
          <span>其余证券差额合计 <Signed value={a.pnl - b.pnl - stock.gap} /> 元</span>
        </div>
        <div className="mt-trades" key={stock.code}>
          <Transactions code={stock.code} book={a} label={labels[arm]} />
          <Transactions code={stock.code} book={b} label={labels.hold} />
        </div>
      </div>
    </div> : <p>两组在所选区间均无持仓和成交。</p>}
  </>;
}

function Comparison({ period, arm, choose }: { period: Period; arm: Arm; choose: (arm: Arm) => void }) {
  return <>
    <div className="mt-meta">
      <span>{period.end} 15:00 估值</span>
      <span>原池等权 <Signed value={period.benchmark} rate /></span>
      <span className={period.observed < period.expected ? 'mt-warn' : ''}>五分钟快照 {period.observed}/{period.expected}</span>
      {period.partial > 0 && <span className="mt-warn">行情不全 {period.partial} 个时点</span>}
      {period.missingDays.length > 0 && <span className="mt-warn">整日缺失 {period.missingDays.join('、')}</span>}
      {period.missingCloses.length > 0 && <span className="mt-warn">缺收盘 {period.missingCloses.join('、')}</span>}
    </div>
    {period.after && <p>沿用各组上个收盘的持仓和权益。三交易日窗口可能重叠，不能当作独立样本。</p>}
    <div className="mt-table">
      <table aria-label="五组规则表现">
        <thead><tr>{['规则', '期初／元', '期末／元', '扣费收益', '净损益／元', '费用／元', '最大回撤', '成交／笔', '提前卖／笔', '买回／证券日']
          .map(label => <th key={label}>{label}</th>)}</tr></thead>
        <tbody>{(Object.keys(labels) as Arm[]).map(key => {
          const book = period.arms[key];
          return <tr key={key} data-active={key === arm}>
            <th scope="row">{key === 'hold' ? <span>{labels.hold} · 对照</span> :
              <button aria-pressed={key === arm} onClick={() => choose(key)}>{labels[key]}</button>}</th>
            <td>{cash(book.opening)}</td><td>{cash(book.closing)}</td><td><Signed value={book.net} rate /></td>
            <td><Signed value={book.pnl} /></td><td>{cash(book.fees)}</td><td><Signed value={-book.drawdown} rate /></td>
            <td>{book.fills}</td><td>{book.earlySells}</td><td>{book.repurchases}</td>
          </tr>;
        })}</tbody>
      </table>
    </div>
    <Attribution key={arm + period.end + period.first} period={period} arm={arm} />
  </>;
}

function Results({ report, mode, executionLinked }: { report: Report; mode: Mode; executionLinked: boolean }) {
  const { observation, schedule } = report;
  const [forward, observe] = useState(false);
  const [index, pick] = useState(0);
  const [arm, choose] = useState<Arm>('lock');
  const periods = forward ? observation.periods : report.history;
  const period = periods[index];
  return <div className="mt-body">
    <div className="mt-filters">
      <button aria-pressed={!forward} onClick={() => { observe(false); pick(0); }}>历史复验</button>
      <button aria-pressed={forward} onClick={() => { observe(true); pick(0); }}>
        登记后观察 {observation.elapsed ?? '—'}/{schedule.length} 日
      </button>
      {period && mode === 'momentumSelection' && <strong>{period.first} 至 {period.end} 15:00</strong>}
      {period && mode === 'momentumTrial' && <select aria-label="动量复验区间" value={index} onChange={event => pick(Number(event.target.value))}>
        {periods.map((p, i) => <option key={i} value={i}>{'after' in p && p.after
          ? '三日 · ' + p.after + ' 收盘 → ' + p.end + ' 收盘'
          : '全段 · ' + p.first + ' 至 ' + p.end}</option>)}
      </select>}
      <span>股票池 {report.symbols} 只 · 每组初始 {cash(report.capital)} 元</span>
    </div>
    {forward && <p>{schedule[0]} 至 {schedule[schedule.length - 1]} · 各组从现金重新开始，按登记日程复验，不继承历史持仓。</p>}
    {!period ? <p role="status">{observation.reason ?? '暂无可核对的复验区间'}</p>
      : 'horizons' in period ? <MomentumSelection key={String(executionLinked)} period={period}
        version={report.version} fingerprint={report.fingerprint} forward={forward} executionLinked={executionLinked} />
      : <Comparison key={String(forward)} period={period} arm={arm} choose={choose} />}
    <div className="mt-notes">
      {mode === 'momentumTrial' && <p>后三组均以最短持有两日为基础。提前退出须同时触发原卖出信号且市值低于含买费成本，仍遵守 T+1。禁止买回从卖出成交起持续到当日收盘。</p>}
      <p>使用 #{report.version} 决策快照，缺失时点不补成交。{report.createdAt.slice(0, 16).replace('T', ' ')} 登记
        <span title={report.fingerprint}> {report.fingerprint.slice(0, 12)}</span>，仅做模拟对照，不会自动切换策略。</p>
    </div>
  </div>;
}

function LoadReport({ version, day, mode, executionLinked }: Source & { mode: Mode; executionLinked: boolean }) {
  const [report, set] = useState<Report | { reason: string }>();
  const [error, fail] = useState('');
  const [attempt, retry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    api<Report | { reason: string }>('/api/quant/paper/versions/desk-studies', {
      method: 'POST', signal, body: JSON.stringify({ mode, version, date: day || undefined }),
    }).then(data => {
      if (!signal.aborted) {
        set(data);
      }
    }).catch(e => {
      if (!signal.aborted) {
        fail(String(e));
      }
    });
    return () => controller.abort();
  }, [version, day, mode, attempt]);
  if (error) {
    return <p role="alert">{error} <button onClick={() => { fail(''); retry(attempt + 1); }}>重试</button></p>;
  }
  if (!report) {
    return <p role="status">正在核对动量实验登记与决策快照…</p>;
  }
  if ('reason' in report) {
    return <p role="status">{report.reason}</p>;
  }
  return <Results report={report} mode={mode} executionLinked={executionLinked} />;
}

export function MomentumTrial({ version, day, linked, tick, selectionLinked = false, executionLinked = false }: Source & {
  linked: boolean; selectionLinked?: boolean; executionLinked?: boolean; tick: number;
}) {
  const selection = selectionLinked || executionLinked;
  const [open, expand] = useState(linked || selection);
  const [mode, change] = useState<Mode>(selection ? 'momentumSelection' : 'momentumTrial');
  const panel = useRef<HTMLElement>(null);
  useEffect(() => {
    if (linked || selection) {
      change(selection ? 'momentumSelection' : 'momentumTrial');
      expand(true);
      panel.current?.scrollIntoView?.({ block: 'start' });
    }
  }, [linked, selection, executionLinked]);
  return <article id="momentum-trial" ref={panel} className="rw-panel mt-trial" aria-label="五分钟动量复验">
    <header>
      <strong>五分钟动量</strong>
      <span>#{version} 同步回放 · 五组规则 · 独立模拟</span>
      <div className="mt-filters">
        <button aria-pressed={open && mode === 'momentumSelection'} onClick={() => { change('momentumSelection'); expand(true); }}>选股质量</button>
        <button aria-pressed={open && mode === 'momentumTrial'} onClick={() => { change('momentumTrial'); expand(true); }}>退出与买回</button>
      </div>
      <button aria-expanded={open} onClick={() => expand(!open)}>{open ? '收起实验 ↑' : '查看动量实验 ↓'}</button>
    </header>
    {open && <LoadReport key={[mode, version, day, tick].join('/')} version={version} day={day} mode={mode}
      executionLinked={executionLinked} />}
  </article>;
}
