import { useMemo, useState } from 'react';
import { CashLaunches } from './CashLaunches';
import { ExperimentReturnChart } from './ExperimentReturnChart';
import { labels, laterLaunch, segments, validEarlier, type EarlierPart, type EarlierReport, type Segment } from './earlierReport';
import { money, pct, ratio, signed, tone, type Launch, type Ready } from './longHorizonReport';

const views = { performance: '两期表现', starts: '起点与成本', evidence: '统计与核验' };
type Props = { data: EarlierReport; name: Segment; rule: string; choose: (key: string) => void };

function Matrix({ data, name, rule, choose, later }: Props & { later?: Launch }) {
  const part = data.parts[name];
  const { rules, fund } = segments[name];
  const early = part.launches[0];
  const stats = part.summary.rolling[rule].base;
  return <section className="lh-panel lh-q-table">
    <header><h4>同一规则 · 两次独立起步</h4><span>净收益与最大回撤</span></header>
    <table aria-label="两期独立账户表现">
      <thead><tr><th>选择规则</th><th>早期收益</th><th>早期回撤</th><th>后期收益</th><th>后期回撤</th><th>早期胜基金</th></tr></thead>
      <tbody>{rules.map(k => {
        const a = early.accounts[k].base;
        const b = later?.accounts[k]?.base;
        const rolling = part.summary.rolling[k].base;
        return <tr key={k} data-active={rule === k}>
          <th scope="row"><button type="button" aria-pressed={rule === k} onClick={() => choose(k)}>{labels[k]}</button></th>
          {[a.net, a.drawdown, b?.net, b?.drawdown].map((v, i) => v == null ?
            <td key={i}>缺档</td> : <td key={i} className={tone(v)}>{pct(v)}</td>)}
          <td>{rolling.wins[fund]} / {rolling.count}</td>
        </tr>;
      })}</tbody>
    </table>
    <p>{fund} {labels[fund]} 早期 <b className={tone(early.references[fund])}>{pct(early.references[fund])}</b>
      {later && <>，后期 <b className={tone(later.references[fund])}>{pct(later.references[fund])}</b></>}。均按含分配近似，未扣基金买卖费用。</p>
    <p>{labels[rule]}持有一年，{stats.losses} / {stats.count} 个起点亏损，
      最差 <b className={tone(stats.minimum)}>{pct(stats.minimum)}</b>。
      {rule !== 'EP_ONLY' && <>{stats.wins.EP_ONLY} / {stats.count} 个起点胜过原盈价比。</>}窗口重叠。</p>
    {name === 'value' && <p>512890 在早期起点尚未上市，本段统一对比 510880。</p>}
    {early.accounts[rule].base.pending > 0 && <p className="lh-warn">该完整账户有长期缺价，按可得估值核算。</p>}
  </section>;
}

function History({ part, rule, fund }: { part: EarlierPart; rule: string; fund: string }) {
  const { nav, dates } = part;
  const control = rule === 'EP_ONLY' ? '510300' : 'EP_ONLY';
  const capital = nav[rule][0];
  const points = useMemo(() => dates.map((at, i) => ({
    at, equity: nav[rule][i], benchmark: capital * nav[fund][i] / nav[fund][0],
    control: capital * nav[control][i] / nav[control][0],
  })), [dates, nav, rule, fund, control, capital]);
  return <section className="lh-panel lh-chart">
    <header><h4>{labels[rule]} · 早期累计收益</h4><span>每日收盘 · 基金含分配近似</span></header>
    <ExperimentReturnChart key={rule + fund} name={labels[rule]} points={points} capital={capital}
      controlLabel={labels[control]} benchmarkLabel={fund} multiYear />
  </section>;
}

function Years({ part, rule, fund }: { part: EarlierPart; rule: string; fund: string }) {
  const columns = [rule, ...(rule === 'EP_ONLY' ? [] : ['EP_ONLY']), '000300', '510300', fund];
  return <section className="lh-panel">
    <header><h4>早期连续持仓 · 逐年回报</h4><span>首年从 {part.years[0].start} 起算</span></header>
    <table aria-label="早期年度表现">
      <thead><tr><th>年度</th>{columns.map(k => <th key={k}>{k.startsWith('51') ? k : labels[k]}</th>)}<th>比 {fund} / 点</th></tr></thead>
      <tbody>{part.years.map(y => {
        const gap = y.nets[rule] - y.nets[fund];
        return <tr key={y.year}><th scope="row">{y.year}</th>
          {columns.map(k => <td key={k} className={tone(y.nets[k])}>{pct(y.nets[k])}</td>)}
          <td className={tone(gap)}>{signed(gap)}</td></tr>;
      })}</tbody>
    </table>
    <p>沪深 300 为价格指数。510300 和 {fund} 按除息与份额调整。差值单位为百分点。</p>
  </section>;
}

function Breakdown({ data, name, rule }: Omit<Props, 'choose'>) {
  const part = data.parts[name];
  const { fund } = segments[name];
  const item = part.launches[0];
  const selected = item.accounts[rule].base;
  const gap = selected.net - item.references[fund];
  const held = data.audit.parts[name].effects[rule]?.full;
  const choices = part.selections[rule];
  return <section className="lh-panel">
    <header><h4>{labels[rule]} · 早期收益差</h4><span>相较 {fund} <b className={tone(gap)}>{signed(gap)} 个百分点</b></span></header>
    {held ? <>
      <dl className="lh-kpis">
        {(['新增持股', '少持原股', '共有持股', '比原组合']).map((k, i) => {
          const v = [held.added, held.omitted, held.shared, held.net][i];
          return <div key={k}><dt>{k}</dt><dd className={tone(v)}>{signed(v)}</dd></div>;
        })}
      </dl>
      <p>按每日实际持仓与原盈价比组合逐股核账。少持原股为正，说明避开的持仓合计亏损。各项为百分点。</p>
    </> : <p>原盈价比组合将低下行、少跳涨的综合排名与盈价比排名各取一半。它也是本组换股归因的起点。</p>}
    {choices && <p>累计 {choices.total} 个目标名额，相比原组合更换 {choices.changed} 个。{choices.missing} 个名额缺少可比财报。</p>}
    <p>早期交易成本占本金 {ratio(selected.costRate)}，成交 {selected.fills} 笔。
      <strong>两期时长不同，不拼接净值，不计入前向成绩。</strong></p>
  </section>;
}

function Checks({ data, name, rule }: Omit<Props, 'choose'>) {
  const { audit, bounds, repair, coverage } = data;
  const part = data.parts[name];
  const { changes } = audit.parts[name];
  const before = audit.outcomes.original[name][rule];
  const after = part.launches[0].accounts[rule].base.net;
  return <div className="lh-pair lh-q-pair">
    <section className="lh-panel lh-q-table">
      <header><h4>早期每月收益差 · 百分点</h4><span>两段共 9 项 Holm 校正</span></header>
      <table aria-label="早期配对比较">
        <thead><tr><th>规则与参照</th><th>月均差</th><th>95% 区间</th><th>校正 p 值</th></tr></thead>
        <tbody>{segments[name].tests.map(key => {
          const [a, b] = key.split('-');
          const t = part.comparison.tests[key];
          return <tr key={key} data-active={a === rule}><th scope="row">{labels[a]} / {labels[b]}</th>
            {t.adjusted == null ? <td colSpan={3}>差异不足，无法检验</td> : <>
              <td className={tone(t.mean!)}>{signed(t.mean!)}</td>
              <td>{signed(t.lower!)} 至 {signed(t.upper!)}</td><td>{t.adjusted.toFixed(4)}</td></>}</tr>;
        })}</tbody>
      </table>
      <p>{part.comparison.months} 个完整月，按连续 3 个月循环抽样 10,000 次。区间为单项估计，显著性以校正后 p 值低于 0.05 为准。</p>
      <p>财报段 {coverage.signals} 个月共同可评分 {money(coverage.matched)} / {money(coverage.eligible)}，
        最低 {ratio(coverage.minimum)}。每月要求至少 100 只且过半，{coverage.insufficient} 个月不足。</p>
    </section>
    <section className="lh-panel">
      <header><h4>数据与持仓核验</h4><span>复核版 <code>{data.digest.slice(0, 12)}</code></span></header>
      <p>两段共补回 {repair.patch.codes} 个代码、{money(repair.patch.days)} 条证券日记录。
        与通达信重叠 {repair.overlap.sessions} 日，每天最低覆盖 {ratio(repair.overlap.minimum)}。双边价限更正 {bounds.changes} 处参考价。</p>
      <p>当前段 {part.checks.accounts} 套账户，{money(part.checks.accountDays)} 个账户日，
        {money(part.checks.fills)} 笔成交已逐分核对。所选完整账户从 {pct(before)} 修订为 {pct(after)}，
        {changes[rule].targets} 个目标变化，{changes[rule].days} 个交易日净值变化。</p>
      <p>两段共有 {audit.outcomes.changed} 套期末收益变化，带提示账户从 {audit.outcomes.pendingBefore} 降至 {audit.outcomes.pendingAfter}。
        保留长期停牌与终点缺价，最后估值无法保证卖出。</p>
      <table aria-label="截断未来数据复核"><thead><tr><th>历史截点</th><th>评分一致 / 期</th><th>路径一致 / 套</th></tr></thead>
        <tbody>{audit.prefixes.map(c => <tr key={c.through}><th scope="row">{c.through}</th>
          <td>{c.signals}</td><td>{c.paths}</td></tr>)}</tbody>
      </table>
      <p>截断后续数据仍可复现已有账户。历史供应商存在回填风险，不能还原当时的全部原始版本。</p>
    </section>
  </div>;
}

export function EarlierStudy({ report }: { report: Ready }) {
  const [name, setName] = useState<Segment>('quality');
  const [view, open] = useState('performance');
  const [rule, choose] = useState('CASH_VETO');
  const data = report.earlier;
  if (!data) {
    return report.earlierError ? <p role="alert">{report.earlierError}</p> : <p role="status">该截点没有已核验的早期研究。</p>;
  }
  if (!validEarlier(data)) {
    return <p role="alert">早期日历、压力情景、归因或组合净值不一致，已暂停展示跨期数据。</p>;
  }
  const part = data.parts[name];
  const { fund, rules } = segments[name];
  const names = Object.fromEntries(rules.map(k => [k, labels[k]]));
  const first = part.launches[0];
  const later = laterLaunch(report);
  const props = { data, name, rule, choose };
  return <>
    <section className="lh-level">
      <div className="lh-picker">
        <nav aria-label="早期区间">{(['quality', 'value'] as const).map(k =>
          <button type="button" key={k} aria-pressed={name === k} onClick={() => {
            if (k !== name) {
              setName(k);
              choose(k === 'value' ? 'EP_ONLY' : 'CASH_VETO');
            }
          }}>{k === 'value' ? '2018 起 · 盈价比' : '2019 起 · 财报与现金流'}</button>)}</nav>
        {view !== 'starts' && <select aria-label="早期研究规则" value={rule} onChange={e => choose(e.target.value)}>
          {rules.map(k => <option key={k} value={k}>{labels[k]}</option>)}
        </select>}
        <nav aria-label="早期证据">{Object.entries(views).map(([id, label]) =>
          <button type="button" key={id} aria-pressed={view === id} onClick={() => open(id)}>{label}</button>)}</nav>
      </div>
      {view !== 'starts' && <div className="lh-line">
        <span>早期 {first.start} 至 {first.end} · {first.days} 个交易日</span>
        <span>{later ? '后期 ' + later.start + ' 至 ' + later.end : '后期资料未通过核验，仅展示早期'}</span>
        <span>各 {money(data.cases.base.capital)} 元起步 · 收盘估值 · 对照 {fund}</span>
      </div>}
    </section>
    {view === 'performance' && <>
      <div className="lh-pair lh-q-pair"><Matrix {...props} later={later} /><History part={part} rule={rule} fund={fund} /></div>
      <div className="lh-pair lh-q-pair"><Years part={part} rule={rule} fund={fund} /><Breakdown {...props} /></div>
    </>}
    {view === 'evidence' && <Checks {...props} />}
    {view === 'starts' && <CashLaunches key={name} data={{ cases: data.cases, launches: part.launches, summary: part.summary.rolling }}
      initial={rule} initialKind="full" quality={{ names, choose, earlyFund: fund }} />}
  </>;
}
