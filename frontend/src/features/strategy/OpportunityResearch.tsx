import { useState } from 'react';
import { pct, num, type Result, type EventRow } from './opportunityView';
export function EventCard({ v }: { v: EventRow }) {
  return (
    <article className="ot-event">
      <small>
        {v.kind}　{v.at?.slice(0, 16).replace('T', ' ')}　{v.source}
      </small>
      <strong>
        {v.url && /^https?:\/\//.test(v.url) ? (
          <a href={v.url} target="_blank" rel="noreferrer">
            {v.title} ↗
          </a>
        ) : (
          v.title
        )}
      </strong>
      <p>
        {v.beneficiary} · {v.economics}
      </p>
      <div>
        订单金额 {num(v.orderAmount)} 元　最近已知年营收 {num(v.annualRevenue)} 元　比值{' '}
        {pct(v.orderRevenueRatio)}
      </div>
      <div>
        消息前收盘至估值日 {pct(v.sinceEvent)}　{v.outcome && <>五日研究净回报 {pct(v.outcome.net)}</>}
      </div>
      {v.excerpt && (
        <details>
          <summary>当时可见的原文</summary>
          <p>{v.excerpt}</p>
        </details>
      )}
    </article>
  );
}
export function Research({ data }: { data: Result }) {
  const [group, setGroup] = useState('全部'),
    [days, setDays] = useState(2),
    [search, setSearch] = useState('');
  const ms = data.history.metrics ?? [];
  const observed = data.reversal.filter((r) => (r.name + r.code + r.day).includes(search));
  return (
    <div className="ot-grid">
      <section className="rw-panel">
        <header>
          <h4>A06 · 入场与退出研究</h4>
          <span>
            {data.history.start} — {data.history.end}
          </span>
        </header>
        <div className="ot-controls">
          <label>
            候选分组{' '}
            <select value={group} onChange={(e) => setGroup(e.target.value)}>
              {[...new Set(ms.map((r) => r.group))].map((s) => (
                <option key={s}>{s}</option>
              ))}
            </select>
          </label>
          <label>
            持有{' '}
            <select value={days} onChange={(e) => setDays(+e.target.value)}>
              {[2, 3, 5].map((n) => (
                <option key={n} value={n}>
                  {n} 日
                </option>
              ))}
            </select>
          </label>
        </div>
        <table>
          <thead>
            <tr>
              {['分期 / 入场', '到期 / 候选', '隔夜', '盘中', '扣费均值', '同批开盘', '胜率'].map((x) => (
                <th key={x}>{x}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {ms
              .filter((r) => r.days === days && r.group === group)
              .map((r) => (
                <tr key={r.phase + r.mode}>
                  <th>
                    {r.phase} ·{' '}
                    {
                      ({ open: '开盘', pullback: '回踩', confirmation: '确认' } as Record<string, string>)[
                        r.mode
                      ]
                    }
                  </th>
                  <td>
                    {r.count} / {r.total}
                  </td>
                  <td>{pct(r.overnight)}</td>
                  <td>{pct(r.intraday)}</td>
                  <td>{pct(r.net)}</td>
                  <td>{pct(r.pairedOpen)}</td>
                  <td>{pct(r.win)}</td>
                </tr>
              ))}
          </tbody>
        </table>
        <p>
          V1 一万元账户　
          {data.reference?.map((r) => r.phase + ' ' + pct(r.net) + '（' + r.fills + ' 笔成交）').join('　')}
          。账户收益包含选股、仓位和持有期影响。
        </p>
        <p>
          单个候选等名义金额研究。隔夜与盘中合计为毛收益。扣费按每笔 3,333
          元估算，缺分钟、未触发或跨分期未到期不计。各入场方式的有效样本可不同。
        </p>
        {Object.entries(data.history.attribution ?? {}).map(([phase, a]) => (
          <p key={phase}>
            {phase}账户 · 隔夜 {pct(a.overnight)}，盘中含滑点 {pct(a.intraday)}，佣税 {pct(a.cost)}，扣费{' '}
            {pct(a.net)} · {a.reconciled ? '与收盘权益一致' : '存在待核对差额 ' + pct(a.residual)}
          </p>
        ))}
        <details>
          <summary>逐日全部候选 · {data.reversal.length} 条</summary>
          <input
            placeholder="日期、股票名称或代码"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <div className="ot-scroll">
            <table>
              <tbody>
                {observed.map((r) => (
                  <tr key={r.code + r.day}>
                    <th>
                      {r.day}　{r.name} {r.code}
                    </th>
                    <td>#{r.rank}</td>
                    <td>{r.picked ? '原账户买入' : '未买入'}</td>
                    <td>{pct(r.outcome?.net)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      </section>
      <section className="rw-panel">
        <header>
          <h4>A07 · 事件经济影响</h4>
          <span>{data.history.events?.length ?? 0} 条历史信号</span>
        </header>
        <div className="ot-scroll">
          {(data.history.events ?? []).map((e) => (
            <EventCard key={e.id + e.day} v={e} />
          ))}
        </div>
        {data.lesson && (
          <details>
            <summary>{data.lesson.model} · 历史事件研究</summary>
            {[
              data.lesson.finding,
              data.lesson.limitations,
              data.lesson.invalidation,
              data.lesson.nextTest,
            ].map((s, i) => (
              <p key={i}>{s}</p>
            ))}
          </details>
        )}
      </section>
    </div>
  );
}
