import { useState } from 'react';
import { TerminalSeries } from './TerminalSeries';

type Result = {
  key: string;
  capital: number;
  net: number;
  excess: number;
  dd: number;
  fees: number;
  fills: number;
  candidates: number;
  corrA03: number | null;
  issues: Record<string, number>;
  curve: { day: string; net: number; index: number; weight: number }[];
  orders: {
    available: string;
    name: string;
    code: string;
    side: string;
    action: string;
    quantity?: number;
    fee?: number;
    reason?: string;
    note: string;
  }[];
  contributions: { code: string; name: string; pnl: number }[];
};
export type MechanismStudy = {
  start: string;
  split: string;
  end: string;
  symbols: number;
  newsVersions: number;
  methods: Record<string, [string, number, string]>;
  results: Record<string, Result[]>;
  legacy: Record<string, { key: string; capital: number; net: number }[]>;
  coverage: Record<string, { covered: boolean }>;
  examples: { id: string; day: string; name: string; kind: string; title: string; at: string }[];
};
const pct = (n: number) => (n > 0 ? '+' : '') + (n * 100).toFixed(2) + '%';
const availablePct = (value?: number) => (value == null ? '暂无数据' : pct(value));
const pp = (n: number) => pct(n).replace('%', '');
const color = (n: number) => (n > 0 ? 'positive' : n < 0 ? 'negative' : '');
const groups: Record<string, string[]> = {
  A03: ['a03', 'noRisk', 'sector', 'restart', 'both', 'regime', 'fund', 'hold'],
  A05: ['lead', 'lead5', 'lead10', 'lead20', 'hold'],
  A06: ['rev2', 'rev3', 'rev5', 'a03', 'hold'],
  A07: ['event', 'hold'],
};
const labels = { A03: '趋势回踩', A05: '行业领涨', A06: '条件反转', A07: '新闻催化' };
export type AccountFeedback = {
  id: number;
  at?: string;
  status?: string;
  feeShare?: number;
  fees?: number;
  fills?: number;
  pool?: number;
  net?: number;
  missedLeaders?: { code: string; net: number; rejected?: string[] }[];
  recentTrades?: { code: string; side: string; at: string; fee: number }[];
  rule?: string;
  model?: string;
  modelOption?: string;
  modelReason?: string;
  answeredAt?: string;
};
export function AlphaMechanisms({
  study,
  feedback = [], initialGroup, onAccount,
}: {
  study?: MechanismStudy | null;
  feedback?: AccountFeedback[]; initialGroup?: string; onAccount?: (id:string)=>void;
}) {
  const initial = Object.prototype.hasOwnProperty.call(labels, initialGroup ?? '') ? initialGroup as keyof typeof labels : 'A03';
  const [group, setGroup] = useState<keyof typeof labels>(initial);
  const [phase, setPhase] = useState('检验');
  const [cap, setCap] = useState(10000);
  const [key, setKey] = useState(initial==='A05' ? 'lead5' : groups[initial][0]);
  const [cursor, setCursor] = useState(-1);
  if (!study) {
    return (
      <article>
        <header>
          <strong>策略机制对照</strong>
        </header>
        <p>尚无已完成的历史批次。已有模拟账户继续独立运行。</p>
      </article>
    );
  }
  const rows = (study.results[phase] ?? []).filter((r) => r.capital === cap);
  const table = groups[group].map((k) => rows.find((r) => r.key === k)).filter((r): r is Result => !!r);
  const row = table.find((r) => r.key === key) ?? table[0];
  if (!row) {
    return <p>当前区间没有可用结果。</p>;
  }
  const base = rows.find((r) => r.key === (group === 'A05' ? 'lead' : group === 'A07' ? 'hold' : 'a03'));
  const selected = cursor < 0 ? row.curve.length - 1 : Math.min(cursor, row.curve.length - 1);
  const dates = row.curve.map((p) => p.day);
  const issues = Object.entries(row.issues).filter(([, n]) => n > 0);
  const newsDays = dates.filter((d) => study.coverage[d]?.covered).length;
  const legacy = study.legacy[phase]?.find((r) => r.capital === cap && r.key === row.key);
  const switchRow = (k: string) => {
    setKey(k);
    setCursor(-1);
  };
  return (
    <div className="am-study">
      <nav aria-label="投资机制">
        {(Object.keys(labels) as (keyof typeof labels)[]).map((g) => (
          <button
            key={g}
            aria-pressed={group === g}
            onClick={() => {
              setGroup(g);
              switchRow(groups[g][0]);
            }}
          >
            <small>{g}</small> {labels[g]}
          </button>
        ))}
        {onAccount && group!=='A05' && <button onClick={()=>onAccount(group==='A03'?'A03/fixed':group==='A06'?'A06/rev2':'A07/event')}>查看 {group} 研究账户 ↗</button>}
        <span />
        <label>
          样本{' '}
          <select
            value={phase}
            onChange={(e) => {
              setPhase(e.target.value);
              setCursor(-1);
            }}
          >
            <option value="检验">后续检验期</option>
            <option value="开发">开发期</option>
          </select>
        </label>
        <label>
          初始资金{' '}
          <select
            value={cap}
            onChange={(e) => {
              setCap(Number(e.target.value));
              setCursor(-1);
            }}
          >
            <option value={10000}>1 万元</option>
            <option value={100000}>10 万元</option>
          </select>
        </label>
      </nav>
      <div className="al-grid am-grid">
        <article>
          <header>
            <strong>{labels[group]} · 方案对照</strong>
            <span>
              历史回测 · {dates[0]} 至 {dates[dates.length - 1]}
            </span>
          </header>
          <table>
            <thead>
              <tr>
                {['方案', '扣费收益', '超额 / 点', '较对照 / 点', '最大回撤', '成交 / 笔'].map((h) => (
                  <th key={h}>{h}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {table.map((r) => (
                <tr key={r.key} data-chosen={r === row} onClick={() => switchRow(r.key)}>
                  <td>
                    <button aria-pressed={r === row}>{study.methods[r.key][0]}</button>
                  </td>
                  <td className={color(r.net)}>{pct(r.net)}</td>
                  <td className={color(r.excess)}>{pp(r.excess)}</td>
                  <td>{base ? pp(r.net - base.net) : '—'}</td>
                  <td>{pct(-r.dd)}</td>
                  <td>{r.fills}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p>{study.methods[row.key][2]}</p>
          <footer>
            {legacy ? (
              <>
                原日线口径 {pct(legacy.net)}，首根五分钟口径 {pct(row.net)}。两版整手预算和估值也有变化。
              </>
            ) : (
              <>佣金和税费合计 ¥ {row.fees.toFixed(2)} · 日末未平仓按未复权收盘估值。</>
            )}
          </footer>
        </article>
        <article>
          <TerminalSeries
            title={study.methods[row.key][0] + ' · 累计收益'}
            labels={dates}
            selected={selected}
            onPick={setCursor}
            format={pct}
            baseline={0}
            height={195}
            lines={[
              { name: '所选方案', color: '#52adff', values: row.curve.map((p) => p.net) },
              { name: '沪深 300', color: '#99acbf', dashed: true, values: row.curve.map((p) => p.index) },
              ...(base && base !== row
                ? [
                    {
                      name: study.methods[base.key][0],
                      color: '#b392ec',
                      values: base.curve.map((p) => p.net),
                    },
                  ]
                : []),
            ]}
          />
          <footer>
            {dates.length} 个交易日 · 当日股票仓位 {availablePct(row.curve[selected]?.weight)} · 与 A03
            日收益相关系数 {row.corrA03?.toFixed(2) ?? '样本无波动'}
          </footer>
        </article>
      </div>
      <div className="al-grid am-grid">
        <article>
          <header>
            <strong>个股损益贡献</strong>
            <span>含费用、已实现及未实现 · 按绝对金额排序</span>
          </header>
          <div className="al-scroll">
            <table>
              <thead>
                <tr>
                  <th>证券</th>
                  <th>损益 / 元</th>
                  <th>账户贡献 / 百分点</th>
                </tr>
              </thead>
              <tbody>
                {row.contributions.map((p) => (
                  <tr key={p.code}>
                    <td>
                      {p.name} <small>{p.code}</small>
                    </td>
                    <td className={color(p.pnl)}>{p.pnl.toFixed(2)}</td>
                    <td>{pp(p.pnl / cap)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {!row.contributions.length && <p>区间内没有持仓。</p>}
        </article>
        <article>
          <header>
            <strong>信号与成交条件</strong>
            <span>上一收盘决策 · 09:35 撮合</span>
          </header>
          <p>
            候选累计 {row.candidates.toLocaleString()} 股票日，提交 {row.orders.length} 笔委托，模拟成交{' '}
            {row.fills} 笔。缺少可信开盘价量时跳过撮合。
          </p>
          {(group === 'A06' || group === 'A07') && (
            <p>
              本区间 {newsDays} / {dates.length} 个决策日满足近三日每天至少两家新闻源。完整公告覆盖仍未知。
            </p>
          )}
          <p>
            {issues.length
              ? issues.map(([s, n]) => s + ' × ' + n).join(' · ')
              : '当前批次未记录缺价或明显复权跳变。'}{' '}
            公司行动未逐笔入账。
          </p>
          <details>
            <summary>查看委托与未成交原因</summary>
            <div className="al-scroll">
              {row.orders.map((o, i) => (
                <p key={i}>
                  <small>{o.available.slice(0, 10)}</small> {o.name} · {o.side === 'BUY' ? '买' : '卖'} ·{' '}
                  {o.action} {o.quantity ? o.quantity + ' 股' : ''} · {o.reason ?? o.note}
                </p>
              ))}
            </div>
          </details>
          {group === 'A07' && (
            <details open>
              <summary>当时已知的公司催化</summary>
              <div className="al-scroll">
                {study.examples
                  .filter((e) => dates.includes(e.day))
                  .slice(-12)
                  .reverse()
                  .map((e) => (
                    <p key={e.day + e.id}>
                      <small>
                        {e.at.slice(0, 16).replace('T', ' ')} 可用 · {e.kind}
                      </small>
                      <br />
                      {e.title} · {e.day} 进入候选
                    </p>
                  ))}
              </div>
            </details>
          )}
        </article>
      </div>
      {feedback.length > 0 && (
        <article>
          <header>
            <strong>模拟账户给下一轮研发的问题</strong>
            <span>独立账本 · 以下信息不参与上方历史选股</span>
          </header>
          <div className="am-feedback">
            {feedback.map((a) => (
              <details key={a.id}>
                <summary>
                  #{a.id}　
                  {a.id === 1
                    ? '哪些领涨股没有买到'
                    : a.id === 2
                      ? '换手花了多少手续费'
                      : 'AI 与规则如何取舍'}
                </summary>
                <small>{a.at?.slice(0, 16).replace('T', ' ') ?? a.status}</small>
                {a.id === 1 && (
                  <p>
                    账户收益 {availablePct(a.net)}，原池等权 {availablePct(a.pool)}。
                    {(a.missedLeaders ?? []).map((s) => (
                      <small key={s.code}>
                        {s.code}　{pct(s.net)}　{s.rejected?.join('、') || '期间无成交'}
                      </small>
                    ))}
                  </p>
                )}
                {a.id === 2 && (
                  <p>
                    {a.fills ?? '—'} 笔成交，累计费用 ¥ {a.fees?.toFixed(2) ?? '—'}，占本金 {availablePct(a.feeShare)}。
                    {a.recentTrades?.slice(0, 4).map((e, i) => (
                      <small key={i}>
                        {e.at.slice(5, 16).replace('T', ' ')}　{e.code}　{e.side === 'BUY' ? '买入' : '卖出'}
                        　费用 ¥ {e.fee?.toFixed(2)}
                      </small>
                    ))}
                  </p>
                )}
                {a.id > 2 && (
                  <p>
                    模型 {a.modelOption ?? '无答复'} · 规则 {a.rule ?? '无决策'}
                    <br />
                    {a.modelReason || '没有可核对的模型说明。'}
                  </p>
                )}
              </details>
            ))}
          </div>
        </article>
      )}
      <footer>
        历史研究专用 · 同一时点行业成分、同一本金和费用 · 各期重置现金 ·
        本批次不创建账户。反复检验同一段历史会增加选择偏差。
      </footer>
    </div>
  );
}
