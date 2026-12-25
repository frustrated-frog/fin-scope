import { useState } from 'react';

type Settlement = {
  action: '成交' | '未成交';
  price?: number | null;
  quantity?: number | null;
  reason?: string | null;
};
type Event = { side: 'BUY' | 'SELL'; availableAt?: string } & (
  Settlement | { action: '信号'; resolution?: Settlement & { at: string } }
);
export type Signal = Extract<Event, { action: '信号' }>;
export type StockIssue = {
  code: string; reason: string; used: boolean; labelAt: string | null; receivedAt: string | null;
  shares: number | null; value: number | null; events: Event[];
};

function time(at: string | null, day: string) {
  if (!at) {
    return '缺记录';
  }
  return at.startsWith(day) ? at.slice(11, 19) : at.slice(0, 16).replace('T', ' ');
}

function settlement(result: Settlement) {
  if (result.action === '未成交') {
    return '未成交 · ' + (result.reason || '未记载原因');
  }
  const quantity = result.quantity == null ? '缺数量' : result.quantity + ' 股';
  const price = result.price == null ? '缺成交价' : result.price.toFixed(4) + ' 元';
  return '成交 · ' + quantity + ' × ' + price;
}

export function orderText(event: Event) {
  const side = event.side === 'BUY' ? '买入' : '卖出';
  if (event.action !== '信号') {
    return side + settlement(event);
  }
  const outcome = event.resolution;
  return side + '信号 · ' + (outcome
    ? outcome.at.slice(11, 16) + ' ' + settlement(outcome) : '当日无唯一匹配结果');
}

function relevant(row: StockIssue) {
  return Boolean(row.shares || row.events.length);
}

function StockList({ stocks, id, day, at, reason }: {
  stocks: StockIssue[]; id: number; day: string; at: string; reason: (code: string) => string;
}) {
  const related = stocks.filter(relevant);
  const [all, setAll] = useState(false);
  const narrow = !all && related.length > 0;
  const rows = narrow ? related : stocks;
  const events = stocks.flatMap(s => s.events);
  const count = (action: Event['action']) => events.filter(e => e.action === action).length;
  return <>
    <div className="mn-switch">
      <strong>#{id} · {at} 同股记录</strong>
      <span>信号 {count('信号')} · 成交 {count('成交')} · 未成交 {count('未成交')}</span>
      <button type="button" disabled={!related.length} aria-pressed={narrow} onClick={() => setAll(false)}>
        有持仓或委托 {related.length}
      </button>
      <button type="button" aria-pressed={!narrow} onClick={() => setAll(true)}>全部异常 {stocks.length}</button>
    </div>
    <div className="mn-table" key={String(narrow)}>
      <table aria-label={'#' + id + ' ' + at + ' 异常证券与账本'}>
        <thead><tr>
          <th>股票代码</th><th>输入状态</th><th>行情标签</th><th>记录取回时间</th>
          <th>持仓（股）</th><th>账面估值（元）</th><th>同股事件与信号后续</th>
        </tr></thead>
        <tbody>{rows.map(row => <tr key={row.code}>
          <th scope="row">{row.code}</th>
          <td className={row.used ? 'mn-alert' : ''}>
            {row.used ? '已用' : '未用'} · {reason(row.reason)}
          </td>
          <td title={row.labelAt ?? undefined}>{time(row.labelAt, day)}</td>
          <td title={row.receivedAt ?? undefined}>{time(row.receivedAt, day)}</td>
          <td>{row.shares == null ? '未留存' : row.shares.toLocaleString('zh-CN')}</td>
          <td>{row.value != null ? row.value.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
            : row.shares === 0 ? '未持仓' : '缺估值'}</td>
          <td>{row.events.length ? row.events.map((event, i) =>
            <div key={i} title={event.availableAt && '委托可用时刻 ' + event.availableAt}>{orderText(event)}</div>
          ) : '无同股事件'}</td>
        </tr>)}</tbody>
      </table>
    </div>
    <p className="mn-note">股数与估值取自该时点的模拟账本。缓存的取回时刻可能是回退时间。信号只追踪当日唯一匹配的后续结果，后续成交不计入本时点笔数。</p>
  </>;
}

export function MinuteLedger({ at, day, checks, preferred, reason }: {
  at: string; day: string; checks?: { id: number; stocks?: StockIssue[] }[]; preferred?: number;
  reason: (code: string) => string;
}) {
  const books = (checks ?? []).filter((c): c is { id: number; stocks: StockIssue[] } => Boolean(c.stocks?.length));
  const [selected, pick] = useState(preferred);
  const book = books.find(c => c.id === selected) ?? books[0];
  if (!book) {
    return null;
  }
  return <details className="mn-stocks">
    <summary>{at} 异常证券与委托 · {books.map(b => '#' + b.id + ' ' + b.stocks.length + ' 只').join(' · ')}</summary>
    {books.length > 1 && <div className="mn-switch" role="group" aria-label="异常证券账户">
      {books.map(b => <button type="button" key={b.id} aria-pressed={book.id === b.id} onClick={() => pick(b.id)}>
        账户 #{b.id}
      </button>)}
    </div>}
    <StockList key={book.id} id={book.id} day={day} at={at} stocks={book.stocks} reason={reason} />
  </details>;
}
