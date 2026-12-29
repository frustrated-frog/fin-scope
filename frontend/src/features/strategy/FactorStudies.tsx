import { useEffect, useMemo, useState } from 'react';
import { CarryAnnual, CarryLiquidity, Contributions } from './CarryAnnual';
import { CarryChart, CarryPolicy, CarryRisk, CarryTests } from './CarryRisk';
import { annualReview, validCarry, validReinvestment, type CarryReport } from './carryReport';
import { readAlphaReport } from './alphaReportRead';
import { cases, criteria, eras, groups, names, validStudy,
  type Era, type FactorCatalog, type FactorStudy, type Mode, type Part, type Scenario } from './factorReport';
import { FactorRolling } from './FactorRolling';
import { money, pct, signed, tone, type Ready } from './longHorizonReport';
import './FactorStudies.css';

type Response = { status: string; through: string; baseline: string; styles: string; factorStudies?: FactorCatalog };
type State = { source?: Ready; through?: string; data?: FactorCatalog; error?: string; loading?: boolean };
type Detail = Pick<Part, 'metrics' | 'years' | 'seats' | 'stress' | 'attribution' | 'risk'>;
type Choice = { part: Detail; rule: string };
const fund = (p: Detail) => '510880' in p.years[0].nets ? '510880' : '512890';

function useFactors(report?: Ready): State {
  const [state, update] = useState<State>({ loading: true });
  const deferred = !report || (report.factorDeferred && !report.factorStudies);
  useEffect(() => {
    if (!deferred) {
      return;
    }
    const request = new AbortController();
    const timer = window.setTimeout(() => {
      request.abort();
      update({ source: report, error: '因子实验读取超时，请重新读取。' });
    }, 15000);
    readAlphaReport<Response>({ mode: 'longHorizonFactors' }, request.signal).then(result => {
      if (request.signal.aborted) {
        return;
      }
      if (!report && result.status === 'NOT_RUN') {
        update({});
        return;
      }
      const matches = report ? result.baseline === report.digest && report.styleFunds &&
        result.styles === report.styleFunds.digest && result.through === report.through :
        [result.baseline, result.styles].every(hash => /^[a-f0-9]{64}$/.test(hash));
      if (result.status !== 'READY' || !matches || !result.factorStudies || !result.through) {
        throw new Error('因子实验与当前研究或基金参照不一致，请重新读取。');
      }
      update({ source: report, through: result.through, data: result.factorStudies });
    }).catch(error => {
      if (!request.signal.aborted) {
        update({ source: report, error: error instanceof Error ? error.message : '因子实验暂时无法读取。' });
      }
    }).finally(() => window.clearTimeout(timer));
    return () => {
      request.abort();
      window.clearTimeout(timer);
    };
  }, [deferred, report]);
  return deferred ? (state.source === report ? state : { loading: true }) :
    { data: report.factorStudies, through: report.through, error: report.factorError };
}

function Compare({ data, part, rule, choose, carry }: Choice & {
  data: FactorStudy; choose: (rule: string) => void; carry?: CarryReport;
}) {
  const latest = carry?.years[carry.years.length - 1];
  return <section className="lh-panel lh-q-table factor-groups">
    <header><h4>同一起点的扣费表现</h4><span>点选组别查看年度与归因</span></header>
    <table aria-label="实验组收益与回撤">
      <thead><tr><th>实验组</th><th>净收益</th>{carry && <th>复合年化</th>}<th>最大回撤</th>
        {latest ? <th>{latest.end.slice(0, 4)} 至 {latest.end.slice(5)}</th> : <><th>成本占比</th><th>成交笔数</th></>}</tr></thead>
      <tbody>{groups[data.primary].rules.map(k => {
        const m = part.metrics[k].base;
        return <tr data-active={k === rule} key={k}>
          <th scope="row"><button type="button" aria-pressed={k === rule} onClick={() => choose(k)}>
            {names[k]}{k === data.primary && <small> 主组</small>}</button></th>
          <td className={tone(m.net)}>{pct(m.net)}</td>
          {carry && <td className={tone(carry.metrics[k].base.annualized)}>{pct(carry.metrics[k].base.annualized)}</td>}
          <td className={tone(m.drawdown)}>{pct(m.drawdown)}</td>
          {latest ? <td className={tone(latest.nets[k])}>{pct(latest.nets[k])}</td> :
            <><td>{(100 * m.costRate).toFixed(2)}%</td><td>{money(m.fills)}</td></>}
        </tr>;
      })}</tbody>
      {carry && latest && <tbody className="factor-funds">{['000300', '510300', '510880'].map(k => {
        const m = carry.funds[k];
        return <tr key={k}><th scope="row">{k === '000300' ? '沪深 300' : k} <small>参照</small></th>
          {[m.net, m.annualized, m.drawdown, latest.nets[k]].map((v, i) =>
            <td className={tone(v)} key={i}>{pct(v)}</td>)}
        </tr>;
      })}</tbody>}
    </table>
    <p>{carry ? '全期延续持股、现金和应收。年化按实际天数复合折算，年内收益截至 ' + carry.end + '。' :
      '成本含费用与滑点，按初始本金计算。'}原组等权衡量下行风险、连续分红和市场调整强度。</p>
    {part.risk && <p>动态仓位组在 {part.risk.months} 次月末信号中降仓 {part.risk.reduced} 次，
      平均目标仓位 {(part.risk.average * 95).toFixed(1)}%，最低 {(part.risk.minimum * 95).toFixed(1)}%
      （{part.risk.day} 指数年化波动 {(part.risk.peak * 100).toFixed(1)}%）。固定组目标 71.25%。</p>}
  </section>;
}

function Checks({ data, part }: { data: FactorStudy; part: Part }) {
  const test = part.tests[0];
  const gates = Object.entries(part.gates);
  const limit = part.risk?.required;
  const labels = limit == null ? criteria : { ...criteria, drawdown:
    limit > 0 ? '较隔夜组回撤改善至少 5 点' : '较隔夜组回撤加深不超 3 点' };
  const pending = Object.values(part.pending).reduce((a, b) => a + b, 0);
  return <section className="lh-panel factor-checks">
    <header><h4>主组验收 · {names[data.primary]}</h4>
      <span>本段通过 {gates.filter(([, v]) => v).length} / {gates.length} 项</span></header>
    <dl className="lh-q-checks">{gates.map(([key, pass]) =>
      <div key={key}><dt>{labels[key]}</dt><dd className={pass ? 'factor-pass' : 'lh-warn'}>{pass ? '通过' : '未过'}</dd></div>)}</dl>
    <p>主组减原组，{test.months} 个完整月。
      {test.mean === null || test.lower === null || test.upper === null ? '样本不足。' :
        <>月均差 <b className={tone(test.mean)}>{signed(test.mean, 3)} 点</b>，
          95% 区间 [{signed(test.lower, 3)}, {signed(test.upper, 3)}] 点。</>}
      {data.family} 项 Holm 校正后 p {test.adjusted === null ? '无法估计' : test.adjusted.toFixed(4)}。
      区间按三个月分块重采样 10,000 次，历史已反复使用。</p>
    <p>{money(part.checks.accounts)} 本独立账 · {money(part.checks.fills)} 笔成交 · {part.prefixes} 次截断复算
      {pending > 0 && <span className="lh-warn"> · {money(pending)} 本含停牌或权益标记</span>}</p>
    {(part.staleMonths ?? 0) > 0 && <p className="lh-warn">{part.staleMonths} 个信号月的行业名单已超过 18 个月，去银行结果仅供参考。</p>}
  </section>;
}

function Years({ part, rule, year, pick }: Choice & { year: number; pick?: (i: number) => void }) {
  const keys = [rule, 'BALANCED', '000300', '510300', fund(part)];
  return <section className={pick ? 'lh-panel lh-q-table factor-groups' : 'lh-panel'}>
    <header><h4>逐年净收益 · {names[rule]}</h4><span>{pick ? '点选年份查看复盘与缺价压力' : '首尾不足整年按实际期间计'}</span></header>
    <table aria-label="逐年净收益">
      <thead><tr><th>期间</th><th>所选组</th><th>原组</th><th>沪深 300</th><th>510300</th><th>{fund(part)}</th></tr></thead>
      <tbody>{part.years.map((y, index) => {
        const label = <>{y.start.slice(0, 4)}{!y.complete && <small>
          {y.start.slice(5, 7) === '01' ? ' 至 ' + y.end.slice(5) : ' 自 ' + y.start.slice(5)}</small>}</>;
        return <tr key={y.start} data-active={!!pick && index === year}>
          <th scope="row" title={y.start + ' 至 ' + y.end}>{pick ?
            <button type="button" aria-pressed={index === year} onClick={() => pick(index)}>{label}</button> : label}</th>
          {keys.map((k, i) => <td key={i} className={tone(y.nets[k])}>{pct(y.nets[k])}</td>)}
        </tr>;
      })}</tbody>
    </table>
    <p>基金采用历史参考序列，未扣买卖基金的费用。沪深 300 为价格指数。</p>
  </section>;
}

function Stress({ part, rule, carry }: Choice & { carry?: CarryReport }) {
  const stress = part.stress?.[rule];
  return <section className="lh-panel">
    <header><h4>成交与资金压力 · {names[rule]}</h4><span>相同情景下比较</span></header>
    <table aria-label="成交与资金压力">
      <thead><tr><th>独立情景</th><th>净收益</th><th>原组</th><th>差额 / 点</th><th>回撤</th><th>成交笔数</th></tr></thead>
      <tbody>{(Object.keys(cases) as Scenario[]).map(k => {
        const m = part.metrics[rule][k];
        const base = part.metrics.BALANCED[k].net;
        return <tr key={k}><th scope="row">{cases[k]}</th><td className={tone(m.net)}>{pct(m.net)}</td>
          <td className={tone(base)}>{pct(base)}</td><td className={tone(m.net - base)}>{signed(m.net - base)}</td>
          <td className={tone(m.drawdown)}>{pct(m.drawdown)}</td><td>{money(m.fills)}</td></tr>;
      })}</tbody>
    </table>
    <p>每组使用自己的标准账户产生月末目标，分别按现金、整手、停牌和涨跌停约束撮合。</p>
    {carry && <>
      <header><h4>资金使用 · {names[rule]}</h4><span>成本按初始本金计算</span></header>
      <table aria-label="各情景的仓位与成本">
        <thead><tr><th>独立情景</th><th>平均仓位</th><th>累计成本</th><th>复合年化</th><th>回到前高</th></tr></thead>
        <tbody>{(Object.keys(cases) as Scenario[]).map(k => {
          const m = carry.metrics[rule][k];
          return <tr key={k}><th scope="row">{cases[k]}</th>
            <td>{(100 * m.exposure).toFixed(2)}%</td><td>{(100 * m.costRate).toFixed(2)}%</td>
            <td className={tone(m.annualized)}>{pct(m.annualized)}</td><td>{m.recovery ?? '未恢复'}</td>
          </tr>;
        })}</tbody>
      </table>
    </>}
    {stress && <p>标准账户有 {stress.days} 天持有缺少成交价的股票，最高占净值 {(stress.peak * 100).toFixed(2)}%。
      这部分市值折价 20% 后最大回撤 <b className={tone(stress.drawdown)}>{pct(stress.drawdown)}</b>，只调整估值。</p>}
  </section>;
}

function Attribution({ part, rule }: Choice) {
  const { gains, losses } = part.attribution[rule];
  const seats = part.seats?.[rule];
  const m = part.metrics[rule].base;
  return <section className="lh-panel">
    <header><h4>单股损益贡献 · {names[rule]}</h4><span>标准账户 · 元</span></header>
    <Contributions gains={gains} losses={losses} />
    <p>平均仓位 {(m.exposure * 100).toFixed(2)}%{seats && <> · 银行平均 {seats.bank.toFixed(2)} / {seats.slots} 席</>}
      {m.basisGaps > 0 && <> · {m.basisGaps} 笔分配与除权参考价有差异</>}
      {m.pending > 0 && <span className="lh-warn"> · 本组标准账有待核标记</span>}</p>
  </section>;
}

function Experiment({ data }: { data: FactorStudy }) {
  const continuous = useMemo(() => data.primary === 'RISK_PATH' && data.continuous &&
    validCarry(data.continuous, data.parts.latest!.end) ? data.continuous : undefined, [data]);
  const paid = useMemo(() => continuous && data.reinvested && validReinvestment(continuous, data.reinvested)
    ? data.reinvested : undefined, [continuous, data.reinvested]);
  const [reinvest, setReinvest] = useState(false);
  const [year, pick] = useState((continuous?.years.length ?? 1) - 1);
  const [era, select] = useState<Era | 'all'>(continuous ? 'all' : 'latest');
  const [rule, choose] = useState<string>(data.primary);
  const [mode, change] = useState<Mode>('cash');
  const active = era === 'all' && reinvest ? paid : undefined;
  const carry = active ?? (era === 'all' ? continuous : undefined);
  const part = data.parts[era === 'all' ? 'latest' : era]!;
  const review = useMemo(() => carry && annualReview(carry, rule), [carry, rule]);
  const p = carry ?? part;
  const report = carry ?? data;
  const m = p.metrics[rule].base;
  const spread = m.net - p.metrics.BALANCED.base.net;
  const group = groups[data.primary];
  return <>
    {data.continuous && !continuous && <p role="alert">一次入金的资金、期间或持有结果不一致，已保留分段结果。</p>}
    {continuous && data.reinvested && !paid && <p role="alert">派发金额或参照不一致，仅展示原始账户。</p>}
    {carry?.review && !review && <p role="alert">逐年损益或缺价合计与原账不一致，已保留全期结果。</p>}
    <section className="lh-level">
      <div className="lh-picker">
        <h4>{names[rule]}</h4>
        <nav aria-label="因子实验区间">
          {continuous && <button type="button" aria-pressed={era === 'all'} onClick={() => select('all')}>全期一次入金</button>}
          {(Object.keys(eras) as Era[]).filter(k => data.parts[k]).map(k =>
            <button key={k} type="button" aria-pressed={k === era} onClick={() => select(k)}>{eras[k]}</button>)}
        </nav>
        <span>{p.start} 至 {p.end} · 收盘估值</span>
        <small>25 万元 · {carry ? money(carry.days) + ' 个交易日' : '分段重新入金'} · 月末选股 · 次日开盘</small>
      </div>
      {era === 'all' && continuous && paid && <CarryPolicy data={continuous} rule={rule} paid={paid}
        active={Boolean(active)} select={setReinvest} />}
      <div className="factor-summary">
        <span>净收益 <b className={tone(m.net)}>{pct(m.net)}</b></span>
        {carry ? <span>复合年化 <b className={tone(carry.metrics[rule].base.annualized)}>{pct(carry.metrics[rule].base.annualized)}</b></span> :
          <span>较原组合 <b className={tone(spread)}>{signed(spread)} 点</b></span>}
        <span>最大回撤 <b className={tone(m.drawdown)}>{pct(m.drawdown)}</b></span>
        {['000300', '510300', fund(p)].map(k => {
          const value = carry ? carry.funds[k].net : part.refs[k];
          return <span key={k}>{k === '000300' ? '沪深 300' : k} 累计 <b className={tone(value)}>{pct(value)}</b></span>;
        })}
      </div>
    </section>
    <div className="lh-pair factor-pair">
      <Compare data={data} part={p} rule={rule} choose={choose} carry={carry} />
      {carry ? <>
        <CarryChart data={carry} rule={rule} />
        <CarryRisk data={carry} rule={rule} paid={active} />
      </> : <FactorRolling key={era} part={part} rule={rule} mode={mode} onMode={change} />}
      <Years part={p} rule={rule} year={year} pick={review ? pick : undefined} />
      {carry && review && <CarryAnnual data={carry} review={review} year={year} rule={rule} />}
      <Stress part={p} rule={rule} carry={carry} />
      {review && <CarryLiquidity review={review} year={year} rule={rule} />}
      {carry ? <CarryTests data={carry} /> : <Checks data={data} part={part} />}
      <Attribution part={p} rule={rule} />
    </div>
    <div className="lh-line factor-note">
      <span>主组规则 · {group.method}</span>
      <span>登记 {report.plan} · 摘要 <code title={report.digest}>{report.digest.slice(0, 12)}</code></span>
    </div>
  </>;
}

function Catalog({ data, through }: { data: FactorCatalog; through: string }) {
  const [chosen, select] = useState<string>();
  const studies = useMemo(() => Array.isArray(data.studies)
    ? data.studies.filter(s => validStudy(s, through)) : [], [data, through]);
  const current = studies.find(s => s.primary === chosen) ?? studies[0];
  return <div className="factor-studies">
    {Array.isArray(data.errors) && data.errors.map(message => <p role="alert" key={message}>{message}</p>)}
    {studies.length !== data.studies?.length && <p role="alert">部分实验的收益、期间或核对结果不一致，已停止展示。</p>}
    {current ? <>
      <div className="factor-switch">
        <nav aria-label="选择因子实验">{studies.map(s =>
          <button key={s.primary} type="button" aria-pressed={s === current} onClick={() => select(s.primary)}>
            {groups[s.primary].title}</button>)}</nav>
        <span className={current.passed ? 'factor-pass' : 'lh-warn'}>
          {current.passed ? '主组满足新数据观察条件' : '主组未通过全部区间 · 保留原组合'}
        </span>
        <small>历史研究 · 未接入实盘</small>
      </div>
      <Experiment key={current.digest} data={current} />
    </> : <p role="status">暂无通过资料核对的因子实验。</p>}
  </div>;
}

export function FactorStudies({ report }: { report?: Ready }) {
  const { loading, data, error, through } = useFactors(report);
  if (loading) {
    return <p role="status">正在核对因子实验摘要…</p>;
  }
  if (error) {
    return <p role="alert">{error}</p>;
  }
  return data && through ? <Catalog data={data} through={through} /> :
    <p role="status">本次快照没有封存的因子实验，其他研究仍可查阅。</p>;
}
