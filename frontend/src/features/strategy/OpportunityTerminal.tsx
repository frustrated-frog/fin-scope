import { useState } from 'react';
import { pct, num, useView, type Op, type Result } from './opportunityView';
import { EventCard, Research } from './OpportunityResearch';
import { OpportunityFindings } from './OpportunityFindings';
import './OpportunityTerminal.css';
const stages = ['新增机会', '等待入场', '持有机会', '退出观察'];
function Detail({ r }: { r: Op }) {
  const v = r.research,
    d = r.experimental,
    o = r.order;
  return (
    <section className="rw-panel ot-detail">
      <header>
        <h4>
          {r.name} <small>{r.code}</small>
        </h4>
        <span>{r.stage}</span>
      </header>
      <div>
        <small>
          信号可得日 {r.asOf ?? '未知'}　{r.account}
        </small>
        <p>{r.signal ?? '本日没有新入选信号'}</p>
        <dl>
          {[
            ['市场五日', pct(v?.features.market)],
            ['行业五日', pct(v?.features.sector5)],
            ['行业上涨占比', pct(v?.features.breadth)],
            ['日波动', pct(v?.features.risk)],
            ['历史胜率', pct(v?.estimate.win)],
            ['平均盈利 / 平均亏损', num(v?.estimate.payoff)],
            ['较差十分位', pct(v?.estimate.downside)],
            ['最差样本', pct(v?.estimate.worst)],
            ['PE / 倍', num(v?.features.pe)],
            ['营收同比 / %', num(v?.features.revenueGrowth)],
            ['利润同比 / %', num(v?.features.profit)],
            ['财报可得日', v?.features.filingDate?.slice(0, 10) ?? '—'],
          ].map(([k, val]) => (
            <div key={k}>
              <dt>{k}</dt>
              <dd>{val}</dd>
            </div>
          ))}
        </dl>
        <p>
          相似信号 {v?.estimate.horizon ?? '—'} 日历史平均扣费回报 <b>{pct(v?.estimate.net)}</b>　
          {v?.estimate.samples ?? 0} 个到期样本。少于 10 个留空。{v?.estimate.basis}
        </p>
        <p>
          参考前收 {num(v?.price)} 元　单股预算往返成本率 {pct(v?.roundTrip)}
          {v && v.roundTrip == null && '（参考价缺失或按单股预算无法买入一手，未给出扣费分布）'}
        </p>
        {v && (
          <>
            <p>
              相对持有现金（利息按零）　{pct(v.cashEdge)}　历史扣费中位数 {pct(v.estimate.median)}
            </p>
            {!!v.versusHoldings?.length && (
              <p>
                换入相对续持的历史收益差　
                {v.versusHoldings
                  .map((h) => h.name + ' ' + (h.delta * 100).toFixed(2) + ' 个百分点')
                  .join('　')}
              </p>
            )}
            {r.account.startsWith('A06/') && v.price != null && (
              <p>
                V2 回踩参考 {num(v.price * 0.995)}{' '}
                元。完整五分钟线触及并收回此价后，才考虑下一根入场；开盘超过 {num(v.price * 1.035)}{' '}
                元跳过。可卖后反弹 4.5% 兑现、下跌 6% 止损，最长持有三日。
              </p>
            )}
          </>
        )}
        <h5>投资判断与执行</h5>
        <p>本账户方案　{r.reason ?? '未归档账户说明'}</p>
        <p>
          冻结委托　
          {o
            ? (o.side === 'BUY' ? '买入' : '卖出') +
              ' · ' +
              (o.maxShares != null ? num(o.maxShares) + ' 股' : '预算 ' + num(o.budget) + ' 元')
            : '无委托'}
        </p>
        <p>
          实际结果　
          {o?.action
            ? o.action +
              ' · ' +
              (o.quantity ?? 0) +
              ' 股' +
              (o.price ? ' · ' + num(o.price) + ' 元' : '') +
              ' ' +
              (o.reason ?? '')
            : '尚无成交记录'}
        </p>
        {r.holding && (
          <p>
            原持仓 {num(r.holding.lots.reduce((x, p) => x + p[1], 0))} 股　账面成本 {num(r.holding.cost)} 元
          </p>
        )}
        {d && (
          <>
            <h5>独立 V2 · Sol 建议</h5>
            <strong>
              {d.action}　目标权重 {pct(d.weight)}
            </strong>
            <p>{d.reason}</p>
            <p>定价程度　{d.pricedIn}</p>
            <p>替换价值　{d.replacement}</p>
            <p>失效条件　{d.invalidation}</p>
          </>
        )}
        {(r.timeline?.length ?? 0) > 0 && (
          <details>
            <summary>信号、持有与退出记录</summary>
            {r.timeline?.map((s, i) => (
              <p key={i}>
                {s.day}　{s.stage}　{s.note}
              </p>
            ))}
          </details>
        )}
        {v?.events.map((e) => (
          <EventCard key={e.id + e.at} v={e} />
        ))}
      </div>
    </section>
  );
}
export function OpportunityTerminal() {
  const [day, setDay] = useState(''),
    [acct, choose] = useState(''),
    [stage, filter] = useState(''),
    [code, pick] = useState(''),
    [order, sort] = useState('original'),
    [rev, reload] = useState(0);
  const { data, error } = useView<Result>('opportunityDesk', day, '', rev);
  if (!data?.rows) {
    return (
      <div className="rw-context">
        {error || '正在读取当时的机会、委托与持仓…'}{' '}
        <button onClick={() => reload((v) => v + 1)}>刷新机会</button>
      </div>
    );
  }
  const id = acct || data.accounts[0]?.id || '',
    rows = data.rows.filter((v) => v.account === id),
    visible = rows.filter((v) => !stage || v.stage === stage);
  const isReversal = id.startsWith('A06/');
  if (isReversal && order === 'research') {
    visible.sort(
      (a, b) =>
        (b.research?.score ?? -Infinity) - (a.research?.score ?? -Infinity) || a.code.localeCompare(b.code),
    );
  }
  if (isReversal && (order === 'net' || order === 'downside')) {
    const field = order;
    visible.sort(
      (a, b) =>
        (b.research?.estimate[field] ?? -Infinity) - (a.research?.estimate[field] ?? -Infinity) ||
        a.code.localeCompare(b.code),
    );
  }
  const chosen = visible.find((v) => v.code === code) ?? visible[0];
  const f = data.frames[id.split('/')[0]];
  return (
    <div className="ot-terminal">
      <div className="ot-heading">
        <div>
          <small>FINSCOPE / INVESTMENT DESK</small>
          <h3>投资机会与持仓</h3>
        </div>
        <label>
          模拟账户{' '}
          <select
            value={id}
            onChange={(e) => {
              choose(e.target.value);
              pick('');
              filter('');
            }}
          >
            {data.accounts.map((a) => (
              <option key={a.id} value={a.id}>
                {a.title}
              </option>
            ))}
          </select>
        </label>
        <label>
          计划交易日{' '}
          <select value={data.day ?? ''} onChange={(e) => setDay(e.target.value)}>
            {data.dates.map((d) => (
              <option key={d}>{d}</option>
            ))}
          </select>
        </label>
        <button onClick={() => reload((v) => v + 1)}>刷新</button>
      </div>
      <div className="ot-stages">
        {[...stages, ...(rows.some((r) => r.stage === '已结束') ? ['已结束'] : [])].map((s) => (
          <button key={s} aria-pressed={stage === s} onClick={() => filter(s === stage ? '' : s)}>
            <small>{s}</small>
            <b>{rows.filter((r) => r.stage === s).length}</b>
          </button>
        ))}
      </div>
      <div className="ot-grid">
        <section className="rw-panel">
          <header>
            <h4>{stage || '全部投资机会'}</h4>
            <span>
              {isReversal && (
                <select aria-label="候选排序" value={order} onChange={(e) => sort(e.target.value)}>
                  <option value="original">原策略顺序</option>
                  <option value="research">V2 反转评分 ↓</option>
                  <option value="net">历史扣费均值 ↓</option>
                  <option value="downside">下行十分位 ↓</option>
                </select>
              )}
              　{visible.length} 只 · 点选查看
            </span>
          </header>
          {isReversal && (
            <p>
              账户当日共 {rows.length} 只机会，其中 {rows.filter((r) => r.order?.side === 'BUY').length}{' '}
              只有冻结买入委托。原版按冲击和账户约束选股，V2
              只对评分前十二且得分为正的候选检查盘中回踩条件。排序不会改动委托。
            </p>
          )}
          <div className="ot-scroll">
            <table>
              <thead>
                <tr>
                  {[
                    '股票 / 证券',
                    '行业',
                    ...(isReversal ? ['反转评分'] : []),
                    '阶段',
                    '前收 / 元',
                    '历史净回报',
                    '下行十分位',
                    '胜率',
                    '往返成本',
                  ].map((t) => (
                    <th key={t}>{t}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {visible.map((r) => (
                  <tr key={r.code} data-picked={r === chosen}>
                    <th>
                      <button onClick={() => pick(r.code)}>
                        {r.name} <small>{r.code}</small>
                      </button>
                    </th>
                    <td>{r.research?.sector ?? '—'}</td>
                    {isReversal && <td>{num(r.research?.score)}</td>}
                    <td>{r.stage}</td>
                    <td>{num(r.research?.price)}</td>
                    <td>{pct(r.research?.estimate.net)}</td>
                    <td>{pct(r.research?.estimate.downside)}</td>
                    <td>{pct(r.research?.estimate.win)}</td>
                    <td>{pct(r.research?.roundTrip)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {!visible.length && <p>该账户在所选日期没有此类机会。</p>}
          {f?.decision && (
            <>
              <h5>独立 V2 · 市场与现金</h5>
              <p>{f.decision.market}</p>
              <p>{f.decision.cashReason}</p>
            </>
          )}
          {f?.modelError && <p>{f.modelError}</p>}
        </section>
        {chosen ? (
          <Detail r={chosen} />
        ) : (
          <div className="rw-panel">
            <p>选择有记录的日期或阶段查看持仓与决策。</p>
          </div>
        )}
      </div>
      <OpportunityFindings data={data} />
      <Research data={data} />
    </div>
  );
}
