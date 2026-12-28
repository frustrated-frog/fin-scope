import { cases, eras, gateList, labels, names, references, tests, type EarningsReport, type Part, type Rule } from './earningsReport';
import { money, signed, tone } from './longHorizonReport';

const decisions = { middle: '2019–2021', latest: '2022–2026' };
const probability = (v: number | null) => v === null ? '退化' : v.toFixed(4);
const yuan = (v: number) => (v > 0 ? '+' : '') + money(v / 100);

function Gates({ data, p }: { data: EarningsReport; p: Part }) {
  return <section className="lh-panel">
    <header><h4>预先登记的主组条件</h4><span>两段须全部通过</span></header>
    <table aria-label="主组十二项条件"><thead><tr><th>仅验收盈利加速＋同行</th>{eras.map(k =>
      <th key={k} aria-current={data.parts[k] === p}>{decisions[k]}</th>)}</tr></thead>
      <tbody>{gateList.map(k => <tr key={k}><th>{labels[k]}</th>{eras.map(e => {
        const passed = data.parts[e].gates[k];
        return <td key={e} className={passed ? 'eb-ok' : 'lh-warn'}>{passed ? '通过' : '未通过'}</td>;
      })}</tr>)}</tbody></table>
    <p>三项参照为同情景原组、510300 和 512890。年度两种方式均用标准成本。先固定主组，其他组合只能解释差异。</p>
  </section>;
}

function Tests({ p }: { p: Part }) {
  return <section className="lh-panel">
    <header><h4>主组减对照 · 月均差</h4><span>{p.tests.BALANCED.months} 个完整月 · 单位为百分点</span></header>
    <table aria-label="完整月配对检验"><thead><tr>
      <th>对照</th><th>差值</th><th>单项 95% 区间</th><th>原始 p</th><th>校正 p</th>
    </tr></thead><tbody>{tests.map(k => {
      const row = p.tests[k];
      return <tr key={k} data-main={k === 'BALANCED'}><th>{k === '510300' || k === '512890' ? references[k] : names[k]}</th>
        <td className={tone(row.mean)}>{signed(row.mean, 3)}</td>
        <td>{signed(row.lower, 3)} 至 {signed(row.upper, 3)}</td>
        <td>{probability(row.p)}</td><td>{probability(row.adjusted)}</td></tr>;
    })}</tbody></table>
    <p>完整月份至少 18 个。三个月循环分块，配对重采样 10,000 次，双侧检验。两段共 22 项统一进行 Holm 校正。
      退化序列保留名额，不给出 p 值。</p>
    <small>不使用重叠年度推断显著性。历史数据可能存在幸存偏差，不能代表未来收益。</small>
  </section>;
}

function Issues({ p, rule }: { p: Part; rule: Rule }) {
  const risk = p.risk[rule];
  const entries = Object.entries(risk.rights);
  const marks = risk.marks.filter(m => m.case === 'base');
  return <section className="lh-panel">
    <header><h4>{names[rule]} · 估值与权益</h4><span>全期及重启 · 五情景</span></header>
    <p>共 {(p.windows.length + 1) * 5} 本账，原始待核 {risk.pending} 本。期末无成交 {risk.endStale} 本，
      另有 {risk.basisGaps} 次分配参考口径差异，按原条款入账。</p>
    <p>配股价差已核对，未认购，保留原标记。{entries.length
      ? entries.map(([k, n]) => k + ' 出现 ' + n + ' 次').join('，') + '。' : '本组无此记录。'}</p>
    <h5>标准账户的无成交端点</h5>
    {marks.length ? <table aria-label="无成交估值"><thead><tr>
      <th>估值日</th><th>方式</th><th>代码</th><th>股数</th><th>元 / 股</th><th>下次有成交</th>
    </tr></thead><tbody>{marks.map(m =>
      <tr key={m.trial + m.day + m.code}><th>{m.day}</th><td>{m.trial ? '重启' : '连续'}</td><td>{m.code}</td>
        <td>{money(m.shares)}</td><td>{m.mark.toFixed(2)}</td><td>{m.nextDay ?? '截至期末无成交'}</td></tr>)}
    </tbody></table> : <p>标准账户没有无成交的月末估值记录。</p>}
    <p>连续持仓会同时检查窗口开端与末端。下一次成交日仅供复核，估值未按后来价格回填。</p>
    <div className="lh-line"><span>{money(p.checks.accounts)} 本账 · {money(p.checks.priceChecks)} 笔价限复核</span>
      <span>{p.checks.controls} 本原账逐笔一致</span></div>
    <p>已截断未来数据重算 {p.prefixes.reduce((n, r) => n + r.paths, 0)} 条路径。</p>
    <small>{p.prefixes.map(r => r.through).join(' / ')}</small>
  </section>;
}

function Pnl({ p }: { p: Part }) {
  return <section className="lh-panel">
    <header><h4>逐股损益差额</h4><span>{cases.base} · 全期 · 元</span></header>
    {p.relative.map(r => <div key={r.left}>
      <div className="eb-caption"><strong>{names[r.left]} 减 {names[r.right]}</strong>
        <b className={tone(r.cents)}>{yuan(r.cents)} 元</b></div>
      {r.count ? <table aria-label={names[r.left] + '逐股差额'}><thead><tr>
        <th>正贡献</th><th>金额 / 元</th><th>负贡献</th><th>金额 / 元</th>
      </tr></thead><tbody>{Array.from({ length: Math.max(r.gain.length, r.loss.length) }, (_, i) =>
        <tr key={i}><td>{r.gain[i]?.code ?? '无更多'}</td><td className="lh-up">{r.gain[i] && yuan(r.gain[i].cents)}</td>
          <td>{r.loss[i]?.code ?? '无更多'}</td><td className="lh-down">{r.loss[i] && yuan(r.loss[i].cents)}</td></tr>)}
      </tbody></table> : <p>两组逐股损益相同。</p>}
    </div>)}
    <p>按全期逐日损益汇总，含费用与应收。正负各列前五位，总差额按全部股票核算。差额同时受选股、持仓和交易时点影响。</p>
  </section>;
}

export function EarningsChecks({ p, data, rule }: { p: Part; data: EarningsReport; rule: Rule }) {
  return <>
    <div className="eb-grid"><Gates data={data} p={p} /><Tests p={p} />
      <Issues p={p} rule={rule} /><Pnl p={p} /></div>
    <div className="lh-line">
      <span>协议 {data.plan} · 分红原档 {data.parent.slice(0, 12)} · 独立回放 {data.study.slice(0, 12)}</span>
      <span>逐股 {data.seats.slice(0, 12)} · 权益 {data.ledger.slice(0, 12)} · 报告 {data.digest.slice(0, 12)}</span>
    </div>
  </>;
}
