import { accountOutcomes } from './PollEvidence';
import { count, time } from './minuteExecutionReport';
import {
  orderIssues, orderResults, scopes, type Opportunity, type OrderRow, type OrderScope, type OrderSelection,
} from './minuteOrderTrace';

const missing: Record<string, string> = { ...accountOutcomes, NO_POLL: '无轮询记录', NO_CURRENT: '无当期行情' };

function status(window: Opportunity) {
  if (window.state === 'MISSING') {
    return (window.reason && missing[window.reason]) || '缺账';
  }
  return { RECORDED: '已入账', PENDING: '待截止', INACTIVE: '未持续运行' }[window.state];
}

function reason(row: OrderRow) {
  const details = [];
  if (row.issue) {
    details.push(orderIssues[row.issue] ?? '待核对');
  }
  if (row.outcome === 'FILLED' && row.quantity != null && row.price != null) {
    details.push(count(row.quantity) + ' 股 × ' + row.price.toFixed(4) + ' 元');
  } else if (row.reason && row.outcome !== 'EXPIRED') {
    details.push(row.reason);
  }
  if (row.nextAt) {
    details.push('恢复入账 ' + row.nextAt);
  }
  if (row.outcome === 'REPLACED') {
    details.push('原计划已被替换');
  }
  return details.join(' · ') || '—';
}

export function MinuteOrders({ orders, scope, change, book, active, select, filter, reconstructed }: {
  orders: OrderSelection; scope: OrderScope; change: (scope: OrderScope) => void;
  book: number; active: string; select: (at: string) => void; filter: (id: number) => void;
  reconstructed?: boolean;
}) {
  if (!orders) {
    return <p>此报告缺少委托明细，无法判断成交与过期数量。</p>;
  }
  const { all, review, related, blocked, blocks, outcomes, unreadable } = orders;
  const labels = { related: active + ' 关联 ' + related.length, review: '需复核 ' + review.length,
    all: '全部委托 ' + all.length, blocked: '发单前拦截 ' + blocked + ' 只次' };
  const rows = scope === 'blocked' ? [] : orders[scope];
  const empty = {
    blocked: '可读记录中没有因缺少完整撮合窗口而拦截的委托。',
    related: active + ' 暂无可关联的当日新单。',
    review: '可读委托中暂无需复核的记录。',
    all: '可读记录中没有当日新发委托。',
  };
  function clock(at: string) {
    return <button type="button" aria-pressed={active === at} onClick={() => select(at)}>{at}</button>;
  }
  function account(id: number) {
    return <button type="button" aria-pressed={book === id} onClick={() => filter(book === id ? 0 : id)}>#{id}</button>;
  }
  return <>
    <div className="me-order-filter">
      <nav aria-label="委托范围">{scopes.map(s => <button type="button" key={s} aria-pressed={s === scope}
        onClick={() => change(s)}>{labels[s]}</button>)}</nav>
      <span>{book ? '#' + book : '全账户'} · 新发 {all.length} 笔
        {[...outcomes].map(([key, n]) => ' · ' + orderResults[key] + ' ' + n)}</span>
    </div>
    {unreadable > 0 && <p role="alert">当日全账户有 {unreadable} 个账本点位缺证，以下仅统计可读记录。</p>}
    {!(scope === 'blocked' ? blocks : rows).length && <p>{empty[scope]}</p>}
    {scope === 'blocked' && blocks.length > 0 &&
      <div className="me-scroll"><table className="me-orders" aria-label="发单前拦截">
        <thead><tr><th>账户</th><th>收线</th><th>数量</th><th>未发单证券 · 无完整撮合窗口</th></tr></thead>
        <tbody>{blocks.map(b => <tr key={b.at + '-' + b.id} data-active={b.at === active}>
          <th>{account(b.id)}</th><td>{clock(b.at)}</td><td>{b.codes.length} 只</td><td>{b.codes.join('、')}</td>
        </tr>)}</tbody></table></div>}
    {rows.length > 0 &&
        <div className="me-scroll" key={scope + book}>
          <table className="me-orders" aria-label="逐笔委托追踪">
            <thead><tr><th>账户</th><th>证券 · 方向</th><th>信号收线</th><th>可用时间</th><th>可撮合收线</th>
              <th>结果</th><th>结果收线</th><th>原因与后续</th></tr></thead>
            <tbody>{rows.map((r, i) => <tr key={i} data-active={related.includes(r)}>
              <th>{account(r.id)}</th><td>{r.code} · {r.side === 'BUY' ? '买入' : '卖出'}</td>
              <td>{clock(r.at)}</td><td title={r.availableAt}>{r.availableAt ? time(r.availableAt) : '缺证'}</td>
              <td>{r.windows.length ? r.windows.map(w => <div key={w.at} className={w.state === 'MISSING' ? 'me-warn' : ''}>
                {w.state === 'PENDING' ? w.at : clock(w.at)} {status(w)}{r.entryAt && ' · 指定'}
              </div>) : r.outcome === 'REPLACED' ? '撮合前被替换' : r.issue === 'ORDER_NO_WINDOW' ? '无窗口' : '缺证'}</td>
              <td className={r.issue ? 'me-warn' : ''}>{orderResults[r.outcome]}</td>
              <td>{r.resultAt ? clock(r.resultAt) : '—'}</td><td>{reason(r)}
                {r.planAt && <small title={r.planAt}>计划 {r.planAt.slice(5, 16).replace('T', ' ')}</small>}</td>
            </tr>)}</tbody>
          </table>
        </div>}
    <p>{reconstructed ? '按当日留存的账本复核。' : orders.source === 'LEDGER'
      ? '按原报告点位补查主账本，原验收结论不变。' : '委托证据随验收报告留存。'}
      只跟踪当日主账本新发委托。发单前拦截另计，缺账无法证明本可成交。</p>
  </>;
}
