import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import { pct, num, type Result, type EventRow } from './opportunityView';
export function EventCard({ v }: { v: EventRow }) {
  const i = v.impact;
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
        订单金额 {num(i ? i.orderAmount : v.orderAmount)} 元　最近已知年营收{' '}
        {num(i ? i.annualRevenue : v.annualRevenue)} 元　比值 {pct(i ? i.scale : v.orderRevenueRatio)}
      </div>
      <div>
        事件前参考价至估值时点 {pct(v.sinceEvent)}　{v.outcome && <>五日研究净回报 {pct(v.outcome.net)}</>}
      </div>
      {v.pricedThrough && (
        <small>
          估值截至 {v.pricedThrough.replace('T', ' ')}　
          {v.eventVolume != null ? (
            <>事件后完整五分钟成交量 {num(v.eventVolume)} 股</>
          ) : (
            <>
              成交额相对事件前均值 {num(v.amountMultiple)} 倍　市盈率变化 {num(v.peChange)} 倍
            </>
          )}
        </small>
      )}
      {i && (
        <details>
          <summary>盈利影响与市场定价 · {v.reports?.length ?? 1} 条报道</summary>
          <p>
            历史净利率 {pct(i.netMargin)}　毛利率 {pct(i.grossMargin)}　正常年度归母利润 {num(i.normalProfit)}{' '}
            元（{i.years} 年数据）　财报可得日 {i.available?.slice(0, 10) ?? '—'}
          </p>
          <p>
            合同份额 {pct(i.contractShare)}　权益比例 {pct(i.ownerShare)}　履约期 {num(i.termYears)} 年
          </p>
          <p>
            履约全期归属利润情景 {num(i.projectedProfit)} 元　年度影响 / 正常年度利润 {pct(i.annualImpact)}
          </p>
          <p>{i.reason}。公司历史利润率是估算依据，单个项目实际利润率可能不同。</p>
          <p>
            同期市场 {pct(v.marketMove)}　同行业 {pct(v.sectorMove)}　个股减行业{' '}
            {v.abnormal == null ? '—' : (100 * v.abnormal).toFixed(2) + ' 个百分点'}
          </p>
          {!!v.updates?.length && (
            <>
              <h5>后续披露 · 不回填首次判断</h5>
              {v.updates.map((u, j) => (
                <p key={u.at + j}>
                  {u.at.slice(0, 16).replace('T', ' ')}　{u.title}　期限 {num(u.impact.termYears)}{' '}
                  年，归属利润情景 {num(u.impact.projectedProfit)} 元，年度影响 {pct(u.impact.annualImpact)}。
                  {u.impact.reason}
                </p>
              ))}
            </>
          )}
          {v.reports?.map((r, j) => (
            <p key={r.id + r.at + j}>
              {r.at.slice(0, 16).replace('T', ' ')}　{r.source}　
              {r.url && /^https?:\/\//.test(r.url) ? (
                <a href={r.url} target="_blank" rel="noreferrer">
                  {r.title} ↗
                </a>
              ) : (
                r.title
              )}
            </p>
          ))}
        </details>
      )}
      {v.excerpt && (
        <details>
          <summary>当时可见的原文</summary>
          <p>{v.excerpt}</p>
        </details>
      )}
    </article>
  );
}
function EventArchive({ data }: { data: Result }) {
  const [page, turn] = useState(1),
    [kind, filter] = useState(''),
    [economic, deduplicate] = useState(!!data.economicSummary?.groups),
    [value, type] = useState(''),
    [query, search] = useState(''),
    [records, set] = useState<{ total: number; items: EventRow[] }>(),
    [error, fail] = useState('');
  useEffect(() => {
    const ctrl = new AbortController();
    fail('');
    set(undefined);
    api<{ total: number; items: EventRow[] }>('/api/quant/paper/versions/desk-studies', {
      method: 'POST',
      signal: ctrl.signal,
      body: JSON.stringify({ mode: 'eventPopulation', version: 1, page, eventKind: kind, query, economic }),
    })
      .then((v) => {
        if (!ctrl.signal.aborted) {
          set(v);
        }
      })
      .catch((e) => {
        if (!ctrl.signal.aborted) {
          fail(String(e));
        }
      });
    return () => ctrl.abort();
  }, [page, kind, query, economic]);
  return (
    <>
      <div className="ot-controls">
        <select
          aria-label="事件统计口径"
          value={economic ? 'groups' : 'reports'}
          onChange={(e) => {
            deduplicate(e.target.value === 'groups');
            turn(1);
          }}
        >
          <option value="groups">按经济事件归并</option>
          <option value="reports">逐条原始报道</option>
        </select>
        <select
          aria-label="事件类型"
          value={kind}
          onChange={(e) => {
            filter(e.target.value);
            turn(1);
          }}
        >
          {['', ...new Set(data.eventGroups?.map((r) => r.kind))].map((k) => (
            <option key={k} value={k}>
              {k || '全部类型'}
            </option>
          ))}
        </select>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            search(value);
            turn(1);
          }}
        >
          <input
            aria-label="搜索历史事件"
            placeholder="公司、代码或事件"
            value={value}
            maxLength={64}
            onChange={(e) => type(e.target.value)}
          />
          <button>搜索</button>
        </form>
      </div>
      <div className="ot-scroll">
        {records?.items.map((v) => (
          <EventCard key={v.id + v.at} v={v} />
        ))}
      </div>
      <div className="ot-controls">
        <button disabled={page <= 1} onClick={() => turn((p) => p - 1)}>
          上一页
        </button>
        <span>
          {error || (records ? page + ' / ' + Math.max(1, Math.ceil(records.total / 12)) : '读取中…')}
        </span>
        <button disabled={!records || page * 12 >= records.total} onClick={() => turn((p) => p + 1)}>
          下一页
        </button>
      </div>
    </>
  );
}

export function Research({ data }: { data: Result }) {
  const [group, setGroup] = useState('全部'),
    [days, setDays] = useState(2),
    [search, setSearch] = useState('');
  const [archive, openArchive] = useState(false);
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
        {!!data.economicSummary?.groups && (
          <p>
            {data.economicSummary.reports} 条报道初步归并为 <b>{data.economicSummary.groups} 组经济事件</b>
            。其中 {data.economicSummary.projected} 组可估履约全期归属利润，{data.economicSummary.annual}{' '}
            组首次观察时可估年度影响，另有 {data.economicSummary.revisedAnnual ?? 0}{' '}
            组在后续披露中补足。下表按首次观察到的报道统计。
          </p>
        )}
        {!!data.eventCount && (
          <>
            <table>
              <thead>
                <tr>
                  <th>首次观察 / 事件</th>
                  <th>入选 V1</th>
                  <th>到期 / 全部</th>
                  <th>五日净回报</th>
                </tr>
              </thead>
              <tbody>
                {data.eventGroups?.map((g) => (
                  <tr key={g.kind + g.qualified}>
                    <th>{g.kind}</th>
                    <td>{g.qualified ? '是' : '否'}</td>
                    <td>
                      {g.mature} / {g.total}
                    </td>
                    <td>{pct(g.net)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <details onToggle={(e) => openArchive(e.currentTarget.open)}>
              <summary>检索全部 {data.eventCount} 条事件</summary>
              {archive && <EventArchive data={data} />}
            </details>
          </>
        )}
        {data.eventLesson && (
          <details>
            <summary>{data.eventLesson.model} · 入选与未入选事件比较</summary>
            <p>{data.eventLesson.finding}</p>
            <p>{data.eventLesson.limitations}</p>
          </details>
        )}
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
