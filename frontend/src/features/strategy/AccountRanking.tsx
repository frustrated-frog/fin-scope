import { useState } from 'react';
import { api } from '../../shared/api/client';
import { AccountTrend } from './AccountTrend';
import { amount, pct } from './deskPerformance';
import { labels, useView, type Ranking } from './opportunityView';
import './OpportunityTerminal.css';

type Row = Ranking['rows'][number];
const order = { excess: '超额最高', feeRate: '费用占比最高', dd: '回撤最大', net: '扣费收益最高' };
const afterCostLoss = (r: Row) => r.beforeFees != null && r.beforeFees > 0 && r.net != null && r.net < 0;
const filters: Record<string, (r: Row) => boolean> = {
  全部: () => true,
  跑赢基准: r => r.excess != null && r.excess > 0,
  盈利且跑赢: r => r.excess != null && r.excess > 0 && r.net != null && r.net > 0,
  扣费转亏: afterCostLoss,
  暂不可比: r => !!r.reason,
};

interface Props {
  scope?: ReadonlyMap<string, string | undefined>;
  selected?: string;
  onOpen: (id: string, day?: string) => void;
  onChange: () => void;
}

export function AccountRanking({ selected, onOpen, onChange, scope }: Props) {
  const [sort, sortBy] = useState<keyof typeof order>('excess');
  const [filter, filterBy] = useState('全部');
  const [day, setDay] = useState(''),
    [start, setStart] = useState(''),
    [rev, update] = useState(0),
    [msg, notify] = useState(''),
    [busy, setBusy] = useState(false),
    [pending, confirm] = useState<{ id: string; action: string } | null>(null);
  const { data, error } = useView<Ranking>('accountRanking', day, start, rev);
  const accounts = (data?.rows ?? []).filter(r => !scope || scope.has(r.id));
  const rows = accounts.filter(filters[filter]).sort((a, b) => {
    const x = a[sort], y = b[sort];
    if (x == null || y == null) {
      return Number(x == null) - Number(y == null);
    }
    return y - x;
  });
  const endIndex = data?.dates?.indexOf(data.end ?? '') ?? -1;
  const cashWinners = accounts.filter(r => r.weight === 0 && r.excess != null && r.excess > 0).length;
  const span = Math.max(0, (data?.days?.length ?? 0) - 1);
  function range(from: string, to: string) {
    setStart(from);
    setDay(to);
    confirm(null);
    filterBy('全部');
  }
  async function apply() {
    if (!pending || busy) {
      return;
    }
    setBusy(true);
    notify('');
    try {
      await api('/api/quant/paper/versions/desk-studies', {
        method: 'POST',
        body: JSON.stringify({
          mode: 'accountControl',
          version: 1,
          account: pending.id,
          action: pending.action,
        }),
      });
      update((v) => v + 1);
      onChange();
      confirm(null);
      notify('账户操作已生效');
    } catch (e) {
      notify(String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="rw-panel ot-terminal account-ranking" aria-label="账户绩效与管理">
      <header>
        <div className="pa-panel-title"><span className="pa-kicker">RANKING &amp; CONTROL</span><h4>账户绩效与管理</h4></div>
        <span>模拟 · 15:00 收盘 · {span > 0 && `${span} 个收益日 · `}沪深 300
          <b data-sign={Math.sign(data?.benchmark ?? 0)}>{pct(data?.benchmark ?? null)}</b>
        </span>
      </header>
      {data?.rows ? (
        <>
          <div className="ot-controls">
            <div className="rw-switch" aria-label="收盘区间">
              {[1, 3, 5, 10].map(n => <button key={n} disabled={endIndex < n || busy}
                aria-pressed={span === n} onClick={() => range(data.dates[endIndex - n], data.end!)}>
                {n} 日
              </button>)}
            </div>
            <label>起始收盘 <select value={data.start ?? ''} disabled={busy || !data.start}
              onChange={e => range(e.target.value, data.end!)}>
              {data.dates.map(d => <option key={d} disabled={d >= data.end!}>{d}</option>)}
            </select></label>
            <label>结束收盘 <select value={data.end ?? ''} disabled={busy || !data.end}
              onChange={e => range(data.start!, e.target.value)}>
              {data.dates.map(d => <option key={d} disabled={d <= data.start!}>{d}</option>)}
            </select></label>
            <button disabled={busy} onClick={() => { range('', ''); update(v => v + 1); }}>最新区间 ↻</button>
            <label className="rank-sort">排序 <select value={sort} onChange={e => sortBy(e.target.value as keyof typeof order)}>
              {Object.entries(order).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
            </select></label>
          </div>
          <div className="rank-filter" aria-label="绩效筛选">
            {Object.entries(filters).map(([key, match]) => <button key={key} aria-pressed={filter === key}
              onClick={() => filterBy(key)}>{key} <b>{accounts.filter(match).length}</b></button>)}
            <span>{scope && '按上方筛选 · '}{accounts.filter(r => !r.reason).length} 户可比{cashWinners > 0 && ` · 跑赢账户中 ${cashWinners} 户各日收盘均空仓`}</span>
          </div>
          <div className="ot-scroll" key={filter + sort}>
            <table>
              <thead>
                <tr>
                  {['账户 / 版本', '当前状态', '成立以来', '区间权益', '加回税费', '税费 / 元', '扣费收益',
                    '区间超额 / pp', '最大回撤', '平均仓位', '账户管理'].map(label => <th key={label}>{label}</th>)}
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id} data-picked={selected === r.id}>
                    <th>
                      {r.id.startsWith('portfolio/') ? r.title :
                        <button className="rank-link" onClick={() => onOpen(r.id, r.last)}>{r.title} ↗</button>}
                      <small>{r.release} · {r.days} 个收盘日 · {r.last ? r.last.slice(5) + ' 收盘' : '暂无收盘'}</small>
                    </th>
                    <td>{labels[r.state] ?? r.state}</td>
                    <td data-sign={Math.sign(r.since ?? 0)}>{pct(r.since ?? null)}</td>
                    {r.net == null ? (
                      <td className="rank-missing" colSpan={7}>
                        {data.end && (scope?.get(r.id) ?? '') > data.end
                          ? `所选区间早于开户日 ${scope?.get(r.id)}` : r.reason}
                        {r.resumeFrom && <button disabled={busy} onClick={() => range(r.resumeFrom!, data.end!)}>
                          全表从 {r.resumeFrom.slice(5)} 起比较
                        </button>}
                      </td>
                    ) : (
                      <>
                        <td>{r.equity && <AccountTrend values={r.equity.map((equity, i) => ({ at: data.days[i], equity }))}/>}</td>
                        <td data-sign={Math.sign(r.beforeFees ?? 0)}>{pct(r.beforeFees ?? null)}</td>
                        <td>{amount(r.fees ?? null)}<small className="rank-rate">{r.feeRate == null ? '费用缺失' : pct(r.feeRate).replace('+', '')}</small></td>
                        <td data-sign={Math.sign(r.net)}><b>{pct(r.net)}</b>
                          {afterCostLoss(r) && <small className="rank-loss">扣费转亏</small>}
                        </td>
                        <td data-sign={Math.sign(r.excess ?? 0)}>{r.excess == null ? r.reason : amount(r.excess * 100, true)}</td>
                        <td>{pct(r.dd ? -r.dd : r.dd ?? null)}</td>
                        <td>{r.weight == null ? '持仓缺失' : pct(r.weight).replace('+', '')}</td>
                      </>
                    )}
                    <td>
                      {!['STOPPED', 'ARCHIVED'].includes(r.state) && (
                        <>
                          <button
                            onClick={() =>
                              confirm({ id: r.id, action: r.state === 'PAUSED' ? 'RUNNING' : 'PAUSED' })
                            }
                          >
                            {r.state === 'PAUSED' ? '恢复' : '暂停'}
                          </button>
                          <button onClick={() => confirm({ id: r.id, action: 'STOPPED' })}>停止</button>
                        </>
                      )}
                      {/^(A03\/(fixed|managed)|A06\/rev2|A07\/event)$/.test(r.id) &&
                        !data.rows.some((x) => x.id === r.id.split('/')[0] + '/v2') && (
                          <button onClick={() => confirm({ id: r.id, action: 'SUCCESSOR' })}>
                            独立运行 V2
                          </button>
                        )}
                      {/^(A03\/(fixed|managed)|A06\/rev2|A07\/event)$/.test(r.id) &&
                        !['STOPPED', 'PAUSED'].includes(r.state) && (
                          <button onClick={() => confirm({ id: r.id, action: 'SWITCH' })}>切换至 V2</button>
                        )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {!rows.length && <p role="status">当前区间没有符合条件的账户。</p>}
          </div>
          <footer>税费占比按期初权益计算。加回税费保留原成交与滑点。成立以来收益截至各行标注的收盘日。</footer>
        </>
      ) : (
        <p>{error || '正在核对账户收盘记录…'}{error && <button onClick={() => update(v => v + 1)}>重试</button>}</p>
      )}
      {pending && (!scope || scope.has(pending.id)) && (
        <div className="ot-controls pa-confirm-bar">
          <strong>{pending.id}</strong>
          <span>
            {pending.action === 'SUCCESSOR'
              ? '以独立的 1 万元模拟本金启动 V2，原账户继续保留。'
              : pending.action === 'SWITCH'
                ? '暂停原账户的执行，单独启用 V2 模拟账本。持仓、现金和历史收益均不迁移。'
                : pending.action === 'STOPPED'
                  ? '停止后不能恢复，历史记录保留。'
                  : pending.action === 'PAUSED'
                    ? '暂停执行，原委托不再撮合。'
                    : '仅接受恢复之后的新委托。'}
          </span>
          <button disabled={busy} onClick={() => void apply()}>
            确认操作
          </button>
          <button disabled={busy} onClick={() => confirm(null)}>
            取消
          </button>
        </div>
      )}
      {msg && <p role="status">{msg}</p>}
    </section>
  );
}
