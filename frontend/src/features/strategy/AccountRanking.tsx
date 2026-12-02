import { useState } from 'react';
import { api } from '../../shared/api/client';
import { labels, pct, num, useView, type Ranking } from './opportunityView';
import './OpportunityTerminal.css';
export function AccountRanking({ onChange }: { onChange: () => void }) {
  const [day, setDay] = useState(''),
    [start, setStart] = useState(''),
    [rev, update] = useState(0),
    [msg, notify] = useState(''),
    [busy, setBusy] = useState(false),
    [pending, confirm] = useState<{ id: string; action: string } | null>(null);
  const { data, error } = useView<Ranking>('accountRanking', day, start, rev);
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
    <section className="rw-panel ot-terminal">
      <header>
        <h4>账户绩效与管理</h4>
        <span>统一 15:00 收盘 · 沪深 300 · 按区间超额排序</span>
      </header>
      {data?.rows ? (
        <>
          <div className="ot-controls">
            {[
              ['起始收盘', start || data.start, setStart],
              ['结束收盘', day || data.end, setDay],
            ].map(([l, val, fn]) => (
              <label key={String(l)}>
                {String(l)}{' '}
                <select
                  value={String(val ?? '')}
                  onChange={(e) => (fn as (s: string) => void)(e.target.value)}
                >
                  {data.dates.map((d) => (
                    <option key={d}>{d}</option>
                  ))}
                </select>
              </label>
            ))}
            <span>仅同区间且估值完整的账户参与排名</span>
          </div>
          <div className="ot-scroll">
            <table>
              <thead>
                <tr>
                  {[
                    '账户 / 版本',
                    '状态',
                    '成立以来',
                    '区间扣费',
                    '超额 / pp',
                    '最大回撤',
                    '平均仓位',
                    '费用 / 元',
                    '收盘天数',
                    '账户管理',
                  ].map((s) => (
                    <th key={s}>{s}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.rows.map((r) => (
                  <tr key={r.id}>
                    <th>
                      {r.title}
                      <small>
                        {r.release} · {r.id}
                      </small>
                    </th>
                    <td>{labels[r.state] ?? r.state}</td>
                    <td>{pct(r.since)}</td>
                    {r.reason ? (
                      <td colSpan={5}>{r.reason}</td>
                    ) : (
                      <>
                        <td>{pct(r.net)}</td>
                        <td>{num((r.excess ?? 0) * 100)}</td>
                        <td>{pct(r.dd)}</td>
                        <td>{pct(r.weight)}</td>
                        <td>{num(r.fees)}</td>
                      </>
                    )}
                    <td>{r.days}</td>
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
          </div>
        </>
      ) : (
        <p>{error || '正在核对账户收盘记录…'}</p>
      )}
      {pending && (
        <div className="ot-controls">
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
      <small role="status">{msg}</small>
    </section>
  );
}
