import { useEffect, useRef, useState } from 'react';
import { api } from '../../shared/api/client';
import { Panel } from './DeskStudy';
import { fmt, pct, yuan } from './portfolioPlanTypes';
import './PortfolioOrders.css';

const stamp = (at: string) => at.slice(5, 16).replace('T', ' ');
const message = (e: unknown) => (e instanceof Error ? e.message : '读取委托失败');
type Child = {
  at: string;
  sent: number;
  filled: number;
  remaining: number;
  fee: number;
  price: number | null;
  action: string;
  reason: string;
};
type Parent = {
  planAt: string;
  code: string;
  side: string;
  status?: string;
  reason?: string;
  quantity: number;
  quantityAtApproval?: number;
  done: number;
  referencePrice?: number;
  method?: string;
  targetWeight?: number;
  profileDays?: number;
  reasons?: string[];
  sources?: Record<string, { weight: number; at?: string; reason?: string }>;
  children?: Child[];
  amendments?: { at: string; before: number; after: number }[];
};
type Journal = { day: string | null; days: string[]; orders: Parent[]; stockNames: Record<string, string> };
type Props = {
  id: number;
  source: 'account' | 'history';
  revision: number;
  running: boolean;
  member: (version: number) => string;
  onChange: () => void;
};

function OrderDetail({ order, stock, member }: { order: Parent; stock: string; member: Props['member'] }) {
  const children = order.children;
  const complete = children && children.reduce((sum, child) => sum + child.filled, 0) === order.done;
  const fees = complete ? children.reduce((sum, child) => sum + child.fee, 0) : null;
  const average =
    complete && order.done ? children.reduce((sum, c) => sum + c.filled * (c.price ?? 0), 0) / order.done : null;
  return (
    <div className="pf-order-detail">
      <div className="pf-order-heading">
        <strong>
          {stock} · {order.side === 'BUY' ? '买入' : '卖出'}
        </strong>
        <span>
          {order.method === 'Immediate' ? '立即执行' : order.method}
          {order.method === 'VWAP' &&
            (order.profileDays ? ' · ' + order.profileDays + ' 日量曲线' : ' · 历史量不足，按时间均分')}
        </span>
      </div>
      <div className="pf-order-numbers">
        <span>
          批准股数<b>{fmt(order.quantityAtApproval ?? order.quantity, 0)}</b>
        </span>
        <span>
          目标权重<b>{pct(order.targetWeight ?? null)}</b>
        </span>
        <span>
          决策参考价（元）<b>{fmt(order.referencePrice ?? null)}</b>
        </span>
        <span>
          成交均价（元）<b>{fmt(average)}</b>
        </span>
        <span>
          成交费税（元）<b>{fmt(fees)}</b>
        </span>
      </div>
      {Object.entries(order.sources ?? {}).map(([v, s]) => (
        <p className="pf-order-source" key={v}>
          <b>{member(+v)}</b> · 预算加权后 {pct(s.weight)}
          {s.at && ' · 信号 ' + stamp(s.at)}
          {s.reason && ' · ' + s.reason}
        </p>
      ))}
      {!!order.reasons?.length && <p className="pf-order-source">调仓约束 · {order.reasons.join('、')}</p>}
      {children?.length ? (
        <div className="ds-scroll">
          <table aria-label="子单执行明细">
            <thead>
              <tr>
                {['执行时点', '提交 / 成交（股）', '剩余（股）', '成交价', '费税', '执行结果'].map((t) => (
                  <th key={t}>{t}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {children.map((c) => (
                <tr key={c.at}>
                  <td>{stamp(c.at)}</td>
                  <td>
                    {c.sent} / {c.filled}
                  </td>
                  <td>{c.remaining}</td>
                  <td>{fmt(c.price)}</td>
                  <td>{yuan(c.fee)}</td>
                  <td>
                    <b>{c.action}</b>
                    <small>{c.reason}</small>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="ds-note">{children ? '尚无五分钟执行记录。' : '这笔旧委托只保存了汇总数量。'}</p>
      )}
      {order.amendments?.map((a, i) => (
        <p className="pf-order-source" key={i}>
          {stamp(a.at)} · {a.after ? '改量' : '撤单'} · 剩余委托 {a.before} → {a.after} 股
        </p>
      ))}
      {order.reason && <p className="pf-order-source">最新处理 · {order.reason}</p>}
    </div>
  );
}

export function PortfolioOrders({ id, source, revision, running, member, onChange }: Props) {
  const [day, pickDay] = useState(''),
    [code, pickCode] = useState('');
  const [result, setResult] = useState<{ key: string; journal: Journal }>();
  const [error, setError] = useState(''),
    [retry, refresh] = useState(0);
  const [editing, edit] = useState(false),
    [amount, setAmount] = useState('');
  const [busy, setBusy] = useState(false);
  const lock = useRef(false);
  const url = '/api/quant/paper/versions/portfolios/' + id + '/orders';
  const key = [id, source, day].join('/');
  useEffect(() => {
    const abort = new AbortController();
    api<Journal>(url, { method: 'POST', body: JSON.stringify({ source, day: day || null }), signal: abort.signal })
      .then((journal) => {
        if (!abort.signal.aborted && !lock.current) {
          setResult({ key, journal });
          setError('');
        }
      })
      .catch((e) => {
        if (!abort.signal.aborted) {
          setError(message(e));
        }
      });
    return () => abort.abort();
  }, [key, url, day, source, revision, retry]);
  const journal = result?.key === key ? result.journal : undefined;
  const orders = journal?.orders ?? [];
  const order = orders.find((o) => o.code === code) ?? orders[0];
  const editable =
    source === 'account' &&
    running &&
    !!order &&
    ['待成交', '部分成交'].includes(order.status ?? '待成交') &&
    order.quantity > order.done;
  const name = (c: string) => journal?.stockNames[c] || '名称待补';
  const [original, freeze] = useState<Parent>();
  const sameOrder = original?.planAt === order?.planAt && original?.code === order?.code;
  async function amend(remaining: number) {
    if (!original || lock.current) {
      return;
    }
    lock.current = true;
    setBusy(true);
    setError('');
    try {
      const { planAt, code, quantity, done } = original;
      const changed = await api<Journal>(url + '/amend', {
        method: 'POST',
        body: JSON.stringify({ planAt, code, quantity, done, remaining }),
      });
      setResult({ key, journal: changed });
      edit(false);
      onChange();
    } catch (e) {
      setError(message(e));
      edit(false);
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }
  return (
    <Panel
      title="调仓委托与执行"
      aside={
        <label className="pf-order-date">
          决策日
          <select
            aria-label="委托决策日"
            disabled={busy || !journal?.days?.length}
            value={day}
            onChange={(e) => {
              pickDay(e.target.value);
              edit(false);
            }}
          >
            <option value="">最近一批{journal?.day && !day ? ' · ' + journal.day : ''}</option>
            {journal?.days?.map((d) => (
              <option key={d}>{d}</option>
            ))}
          </select>
        </label>
      }
    >
      {error && (
        <p role="alert">
          {error} <button onClick={() => refresh((x) => x + 1)}>刷新委托</button>
        </p>
      )}
      {order ? (
        <div className="pf-order-grid">
          <div className="pf-order-list" aria-label="调仓母单">
            {orders.map((o) => (
              <button
                key={o.code}
                aria-pressed={o.code === order.code}
                disabled={busy}
                onClick={() => {
                  pickCode(o.code);
                  edit(false);
                }}
              >
                <span>
                  <b>{name(o.code)}</b>
                  <small>
                    {o.side === 'BUY' ? '买入' : '卖出'} · {o.status ?? '待成交'}
                  </small>
                </span>
                <span>
                  <b>
                    {o.done} / {o.quantity} 股
                  </b>
                  <small>余 {o.quantity - o.done} 股</small>
                </span>
                <progress aria-label="委托成交进度" max={o.quantity} value={o.done} />
              </button>
            ))}
          </div>
          <div>
            <OrderDetail order={order} stock={name(order.code)} member={member} />
            {editable && !(editing && sameOrder) && (
              <button
                className="pf-order-amend"
                onClick={() => {
                  freeze(order);
                  edit(true);
                  setAmount('');
                }}
              >
                调整剩余委托
              </button>
            )}
            {editable && editing && sameOrder && (
              <form
                className="pf-order-amend"
                onSubmit={(e) => {
                  e.preventDefault();
                  void amend(Number(amount));
                }}
              >
                <label>
                  新余量（股）{' '}
                  <input
                    type="number"
                    required
                    min="1"
                    step="1"
                    max={order.quantity - order.done - 1}
                    value={amount}
                    onChange={(e) => setAmount(e.target.value)}
                  />
                </label>
                <button disabled={busy || !amount}>确认缩量</button>
                <button type="button" disabled={busy} onClick={() => void amend(0)}>
                  撤销剩余委托
                </button>
                <button type="button" disabled={busy} onClick={() => edit(false)}>
                  返回
                </button>
              </form>
            )}
          </div>
        </div>
      ) : (
        <p className="ds-note">{journal ? '当前账本没有可查看的调仓委托。' : !error && '正在读取委托…'}</p>
      )}
    </Panel>
  );
}
