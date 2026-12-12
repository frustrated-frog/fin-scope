import { useState, useEffect } from 'react';
import { api } from '../../shared/api/client';
import { AlphaPair, type Pair } from './AlphaPair';
import { TerminalSeries } from './TerminalSeries';
import { amount, pct } from './deskPerformance';
import { studyUrl, liveUrl, type AlphaVersion, type AlphaAccount } from './alphaCatalog';
import './AlphaResearch.css';
import './AlphaTerminal.css';

export function AlphaRuleDetail({ version: v }: { version: AlphaVersion }) {
  return (
    <section className="rw-panel rw-inspect">
      <header>
        <h4>选中策略</h4>
        <span>{v.id} · 冻结版本 {v.revision??1}</span>
      </header>
      <div className="rw-body">
        <h5>{v.title}</h5>
        <p>{v.rationale}</p>
        {v.rule !== v.rationale && <code className="ar-formula">{v.rule}</code>}
        <dl className="rw-keyvals">
          <div>
            <dt>基准</dt>
            <dd>沪深 300</dd>
          </div>
          <div>
            <dt>最长持有</dt>
            <dd>{v.days} 个交易日</dd>
          </div>
          <div>
            <dt>收盘止损</dt>
            <dd>{v.stop}%</dd>
          </div>
        </dl>
        {v.prediction && <p>可检验预测　{v.prediction}</p>}
        {v.falsifier && <p>失效条件　{v.falsifier}</p>}
        <h6>历史扣费收益</h6>
        <table>
          <thead>
            <tr>
              <th>样本区间</th>
              <th>本金</th>
              <th>收益</th>
              <th>超额 / pp</th>
            </tr>
          </thead>
          <tbody>
            {v.history.map((h) => (
              <tr key={h.phase + h.capital}>
                <td>
                  {h.phase} · {h.start} 至 {h.end}
                </td>
                <td>{h.capital / 10000} 万</td>
                <td data-sign={Math.sign(h.net)}>{pct(h.net)}</td>
                <td>{amount(100 * h.excess, true)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {!v.history.length && <p>该版本尚无已完成回测。</p>}
        <div className="ar-links">
          <a href={studyUrl(v)}>历史研究 ↗</a>
          {v.accounts.map((id) => (
            <a key={id} href={liveUrl(id)}>
              {id.endsWith('/managed') ? 'AI 管理账户' : id.endsWith('/hold') ? '被动对照账户' : '规则账户'} ↗
            </a>
          ))}
        </div>
        {!v.accounts.length && <p>仅保留研究，未开模拟账户。</p>}
      </div>
    </section>
  );
}

function PairComparison() {
  const [open, setOpen] = useState(false);
  const [data, setData] = useState<Pair | null>();
  const [error, fail] = useState('');
  useEffect(() => {
    if (!open) {
      return;
    }
    const ctrl = new AbortController();
    fail('');
    api<{ pair: Pair | null }>('/api/quant/paper/versions/desk-studies', {
      method: 'POST',
      signal: ctrl.signal,
      body: JSON.stringify({ mode: 'alphaPair', version: 1 }),
    })
      .then((v) => {
        if (!ctrl.signal.aborted) {
          setData(v.pair);
        }
      })
      .catch((e) => {
        if (!ctrl.signal.aborted) {
          fail(String(e));
        }
      });
    return () => ctrl.abort();
  }, [open]);
  return (
    <details className="rw-disclosure" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>A03 固定与 AI 配对详情 · 目标仓位、收益差与逐股贡献</summary>
      {open &&
        (error ? (
          <p role="alert">{error}</p>
        ) : data === undefined ? (
          <p>正在读取配对记录…</p>
        ) : (
          <AlphaPair pair={data} />
        ))}
    </details>
  );
}

export function AlphaAccountDetail({
  account: a,
  version: v,
  initialDay,
}: {
  account: AlphaAccount;
  version: AlphaVersion;
  initialDay?: string;
}) {
  const [chosen, choose] = useState(initialDay ?? '');
  const [cursor, setCursor] = useState(-1);
  const session = a.sessions.find((p) => p.day === chosen) ?? a.sessions[0];
  const last = a.curve[a.curve.length - 1];
  const excess = last?.index != null && !last.stale?.length && !last.rights?.length
    ? 100 * (last.net - last.index) : null;
  const h = v.reference.find((row) => row.phase === '检验');
  return (
    <section id="quant-account-detail" className="ar-terminal" aria-label="研究模拟账户详情">
      <article className="rw-panel">
        <header>
          <h4>{a.title}</h4>
          <span>研究模拟 · {a.management} · 人民币 · 沪深 300</span>
        </header>
        <div className="ar-summary">
          <div>
            <small>账户权益 / 元</small>
            <strong>{amount(a.equity)}</strong>
          </div>
          <div>
            <small>收盘累计收益</small>
            <strong data-sign={Math.sign(last?.net ?? 0)}>{pct(last?.net ?? null)}</strong>
          </div>
          <div>
            <small>开户以来超额 / 百分点</small>
            <strong data-sign={Math.sign(excess ?? 0)}>{amount(excess, true)}</strong>
          </div>
          <div>
            <small>可用现金 / 元</small>
            <strong>{amount(a.cash)}</strong>
          </div>
          <div>
            <small>累计税费 / 元</small>
            <strong>{amount(a.fees)}</strong>
          </div>
        </div>
        <footer>
          <span>
            首次交易日 {a.first}　·　{last ? '最近收盘 ' + last.day : '尚无开户后收盘估值'}　·　{a.state}
          </span>
        </footer>
        {last?.halted && <p role="status">组合回撤已触发风控，停止买入并安排退出。</p>}
        {!!last?.stale?.length && <p>缺少未复权收盘，沿用旧估值的证券　{last.stale.join('、')}</p>}
      </article>
      <article className="rw-panel">
        <header>
          <h4>投资机会与决策</h4>
          {session && (
            <select aria-label="研究账户决策日" value={session.day} onChange={(e) => choose(e.target.value)}>
              {a.sessions.map((s) => (
                <option key={s.day}>{s.day}</option>
              ))}
            </select>
          )}
        </header>
        {!session ? (
          <p>首个盘前方案尚未冻结。完成前一交易日数据核对后，这里会列出候选和买卖理由。</p>
        ) : (
          <div className="rw-body">
            <p>
              {session.status}　{session.asOf && '信号截至 ' + session.asOf}　{session.model}　{session.reason && (session.model ? '模型说明　' : '') + session.reason}
            </p>
            {session.coverage && (
              <p>
                新闻覆盖　{session.coverage.covered ? '最近三日每天至少两家来源' : '最近三日来源覆盖不足'} ·
                窗口内公司事件 {session.coverage.events} 条
              </p>
            )}
            {Object.entries(session.issues ?? {}).map(([k, n]) => (
              <p key={k}>
                {k} · {n} 只
              </p>
            ))}
            {session.candidates.length > 0 && (
              <details>
                <summary>查看 {session.candidates.length} 只候选与入选理由</summary>
                {session.candidates.map((c) => (
                  <p key={c.code}>
                    {c.name} {c.code}　{c.sector}　{c.signal}
                  </p>
                ))}
              </details>
            )}
            {session.model && <p>模型说明保留当时的判断。系统按资金权重、最低佣金和整手换算股数，以表中冻结的计划上限为准。</p>}
            {!session.orders.length ? (
              <p>
                {session.status.includes('漏跑') ? '错过撮合窗口，未补单。' : '本次没有委托，维持持仓和现金。'}
              </p>
            ) : (
              <table>
                <thead>
                  <tr>
                    {['证券', '方向', '计划上限', '成交股数', '成交价 / 元', '费用 / 元', '状态与原因'].map((x) => (
                      <th key={x}>{x}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {session.orders.map((o, i) => (
                    <tr key={i}>
                      <th>
                        {o.name} {o.code}
                      </th>
                      <td>{o.side === 'BUY' ? '买入' : '卖出'}</td>
                      <td>{o.maxShares != null ? o.maxShares + ' 股' : o.side === 'BUY' && o.budget != null ? amount(o.budget) + ' 元' : '可卖持仓'}</td>
                      <td>{o.quantity ?? '—'}</td>
                      <td>{o.price ?? '—'}</td>
                      <td>{amount(o.fee ?? null)}</td>
                      <td>
                        {o.action ?? (session.status.includes('漏跑') ? '未执行' : '待撮合')} ·{' '}
                        {o.reason ?? o.note}
                        {!!o.openingQuotes?.length && <details>
                          <summary>开盘行情 · {o.openingQuotes.length} 次请求</summary>
                          {o.openingQuotes.map((quote, j) => <p key={j}>
                            {quote.host.replace("https://", "")} · {quote.requestedAt.slice(11, 19)} 请求 · {quote.receivedAt.slice(11, 19)} 返回
                            {quote.latestBar && ' · 最新行情 ' + quote.latestBar.slice(5, 16).replace('T', ' ')} · {quote.result}
                          </p>)}
                        </details>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        )}
      </article>
      <div className="ar-columns">
        <article className="rw-panel">
          <header>
            <h4>当前持仓</h4>
            <span>
              {a.holdings.length} 只 · 累计成交 {a.fills} 笔
            </span>
          </header>
          {a.holdings.length ? (
            <table>
              <thead>
                <tr>
                  {['证券', '最早买入', '股数', '成本 / 元', '估值 / 元', '浮盈亏 / 元'].map((x) => (
                    <th key={x}>{x}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {a.holdings.map((p) => (
                  <tr key={p.code}>
                    <th>
                      {p.name} {p.code}
                    </th>
                    <td>{p.since}</td>
                    <td>{p.shares}</td>
                    <td>{amount(p.cost)}</td>
                    <td>{amount(p.mark)}</td>
                    <td>{amount(p.pnl, true)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p>当前空仓，现金 ¥ {amount(a.cash)}。</p>
          )}
        </article>
        <article className="rw-panel">
          <header>
            <h4>策略与历史研究</h4>
            <a href={studyUrl(v)}>打开回测 ↗</a>
          </header>
          <div className="rw-body">
            <p>{v.rationale}</p>
            <p>
              最长持有 {v.days} 个交易日 · 个股止损 {v.stop}% ·{' '}
              {a.id.endsWith('/hold') ? '被动等额对照，沿用期初持仓' : '研究账户组合回撤 10% 停止买入'}
            </p>
            {h && (
              <p>
                同风控历史检验 · {h.start} 至 {h.end}　扣费 {pct(h.net)}，超额 {amount(100 * h.excess, true)}{' '}
                个百分点。
              </p>
            )}
          </div>
        </article>
      </div>
      {last && (
        <article className="rw-panel">
          <div className="rw-body">
            <TerminalSeries
              title="开户后累计收益"
              labels={a.curve.map((p) => p.day)}
              selected={cursor < 0 ? a.curve.length - 1 : cursor}
              onPick={setCursor}
              format={pct}
              baseline={0}
              height={160}
              lines={[
                { name: '研究模拟', color: '#52adff', values: a.curve.map((p) => p.net) },
                { name: '沪深 300', color: '#9cb2c8', dashed: true, values: a.curve.map((p) => p.index) },
              ]}
            />
          </div>
        </article>
      )}
      {v.id === 'A03' && <PairComparison />}
    </section>
  );
}
