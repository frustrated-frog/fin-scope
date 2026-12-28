import { useEffect, useMemo, useState } from 'react';
import { readAlphaReport } from './alphaReportRead';
import { CashLaunches } from './CashLaunches';
import { ExperimentReturnChart } from './ExperimentReturnChart';
import { IncomeEvidence, IncomeRisks } from './IncomeEvidence';
import { IncomeTiming } from './IncomeTiming';
import { IncomeWindows } from './IncomeWindows';
import { ParticipationStudy } from './ParticipationStudy';
import { validParticipation } from './participationReport';
import { conditions, eras, incomeRules, periods, validIncome, type Era, type IncomePart, type IncomeReport } from './incomeReport';
import { money, pct, ratio, signed, tone, type Ready } from './longHorizonReport';

const tabs = {
  overview: '三段表现', windows: '滚动一年', participation: '行情参与', starts: '起点与成本',
  timing: '时点压力', risk: '回撤与停牌', evidence: '归因与检验',
};
const formulas: Record<string, string> = {
  BALANCED: '持续分红、低下行与少跳涨、扣除市场后的价格强度各占三分之一。',
  INCOME: '仅保留持续分红和防御排名，各占一半。',
  STRENGTH: '仅保留市场调整强度和防御排名，各占一半。',
  RAW: '三项等权，其中价格强度直接使用原始月收益。',
  QUIET: '60 日低下行波动占三分之二，20 日内最大单日涨幅越低排名越高，占三分之一。',
};
type Select = { data: IncomeReport; era: Era; rule: string; choose: (key: string) => void; switchEra: (key: Era) => void };

function Matrix({ data, era, rule, choose, switchEra }: Select) {
  const [metric, set] = useState<'net' | 'drawdown' | 'delay'>('net');
  const outcome = (k: string, e: Era) => {
    const trials = data.parts[e].launches[0].accounts[k];
    return metric === 'delay' ? trials.delay.net : trials.base[metric];
  };
  const part = data.parts[era];
  const cases = part.summary.rolling[rule].base;
  const fund = periods[era].fund;
  return <section className="lh-panel lh-matrix lh-income-matrix">
    <header><h4>五种规则 · 三次独立起步</h4>
      <div className="lh-mode">{(['net', 'drawdown', 'delay'] as const).map((id, i) =>
        <button key={id} type="button" aria-pressed={metric === id} onClick={() => set(id)}>
          {['净收益', '最大回撤', '延后一天'][i]}</button>)}</div>
    </header>
    <table aria-label="分红与强度分段表现">
      <thead><tr><th>规则</th>{eras.map(k => <th key={k} aria-current={k === era ? 'true' : undefined}>
        {periods[k].label}</th>)}</tr></thead>
      <tbody>{Object.entries(incomeRules).map(([k, name]) => <tr key={k} data-selected={k === rule}>
        <th scope="row"><button type="button" aria-pressed={rule === k} onClick={() => choose(k)}>{name}</button></th>
        {eras.map(e => {
          const value = outcome(k, e);
          return <td key={e}><button type="button" className={tone(value)} aria-pressed={k === rule && e === era}
            aria-label={name + ' ' + periods[e].label + ' ' + pct(value)}
            onClick={() => { choose(k); switchEra(e); }}>{pct(value)}</button></td>;
        })}
      </tr>)}</tbody>
      <tfoot>{['风格基金', '510300'].map(label => <tr key={label}><th scope="row">{label}</th>
        {eras.map(e => {
          const key = label === '510300' ? label : periods[e].fund;
          const v = data.parts[e];
          const x = metric === 'drawdown' ? v.summary.fundDrawdown[key] : v.launches[0].references[key];
          return <td key={e} className={tone(x)}>{pct(x)}</td>;
        })}</tr>)}</tfoot>
    </table>
    <p>首段对照 510880 红利，后两段对照 512890 红利低波。基金含分配近似，未扣买卖费。
      {metric === 'delay' && '仅股票账户延后一个交易日。'}</p>
    <p>所选组合按标准成本持有一年，{cases.losses} / {cases.count} 个起点亏损，
      最差 <b className={tone(cases.minimum)}>{pct(cases.minimum)}</b>，{cases.wins[fund]} 次胜 {fund}。起点重叠。</p>
    <div className="lh-income-gates">
      <strong>三项等权<br />未过条件</strong>
      {eras.map(e => {
        const gates = data.parts[e].summary.gates;
        const missing = Object.keys(conditions).filter(k => !gates[k]);
        return <button key={e} type="button" aria-pressed={e === era && rule === 'BALANCED'}
          onClick={() => { choose('BALANCED'); switchEra(e); }}>
          <small>{periods[e].label}</small>
          <span className={missing.length ? 'lh-warn' : ''}>{missing.map(k => conditions[k]).join('、') || '全部通过'}</span>
        </button>;
      })}
    </div>
  </section>;
}

function Chart({ part, rule, fund }: { part: IncomePart; rule: string; fund: string }) {
  const { nav, dates } = part;
  const capital = nav[rule][0];
  const first = part.launches[0];
  const group = first.accounts[rule];
  const gap = group.base.net - first.references[fund];
  const delayed = group.delay.net - first.references[fund];
  const points = useMemo(() => dates.map((at, i) => ({
    at, equity: nav[rule][i], benchmark: capital * nav[fund][i] / nav[fund][0],
    control: capital * nav['510300'][i] / nav['510300'][0],
  })), [nav, dates, capital, fund, rule]);
  return <section className="lh-panel lh-chart">
    <header><h4>{incomeRules[rule]} · 基准条件</h4><span>每日收盘 · 累计净收益</span></header>
    <dl className="lh-kpis">
      <div><dt>净收益</dt><dd className={tone(group.base.net)}>{pct(group.base.net)}</dd></div>
      <div><dt>最大回撤</dt><dd className={tone(group.base.drawdown)}>{pct(group.base.drawdown)}</dd></div>
      <div><dt>比 {fund} / 点</dt><dd className={tone(gap)}>{signed(gap)}</dd></div>
      <div><dt>晚一天比基金 / 点</dt><dd className={tone(delayed)}>{signed(delayed)}</dd></div>
    </dl>
    <ExperimentReturnChart key={fund + rule + dates[0]} points={points} capital={capital} name={incomeRules[rule]}
      controlLabel="510300" benchmarkLabel={fund} multiYear />
    <p>{formulas[rule]}交易成本占本金 {ratio(group.base.costRate)}，成交 {group.base.fills} 笔。</p>
  </section>;
}

function Years({ part, rule, fund }: { part: IncomePart; rule: string; fund: string }) {
  return <section className="lh-panel lh-q-table">
    <header><h4>连续持仓 · 按年拆分</h4><span>首尾年度按实际交易区间</span></header>
    <table aria-label="所选分红组合逐年回报">
      <thead><tr><th>年度</th><th>{incomeRules[rule]}</th><th>沪深 300</th><th>510300</th><th>{fund}</th><th>比 {fund} / 点</th></tr></thead>
      <tbody>{part.years.map(y => {
        const edge = y.nets[rule] - y.nets[fund];
        return <tr key={y.year}><th scope="row">{y.year}</th>
          {[rule, '000300', '510300', fund].map(k => <td key={k} className={tone(y.nets[k])}>{pct(y.nets[k])}</td>)}
          <td className={tone(edge)}>{signed(edge)}</td></tr>;
      })}</tbody>
    </table>
    <p>逐次剔除一个年度，仅连乘其余年度净值，{part.summary.omitted[rule]} / {part.years.length} 次仍领先 {fund}。未重新交易。</p>
  </section>;
}

function Decision({ data, era }: Pick<Select, 'data' | 'era'>) {
  const part = data.parts[era];
  const { gates, rolling, pending, fundDrawdown } = part.summary;
  const fund = periods[era].fund;
  const starts = rolling.BALANCED.base;
  const base = part.launches[0].accounts.BALANCED.base;
  const total = eras.filter(e => data.parts[e].summary.passed).length;
  return <section className="lh-panel">
    <header><h4>主假设 · 三项等权</h4><span className="lh-warn">{total} / 3 段满足全部条件</span></header>
    <div className="lh-q-checks">{Object.entries(conditions).map(([k, label]) =>
      <div key={k}><span>{label}</span><b className={gates[k] ? '' : 'lh-warn'}>{gates[k] ? '通过' : '未通过'}</b></div>)}</div>
    <p>三项等权的一年起点中，{starts.wins[fund]} / {starts.count} 胜 {fund}，{starts.wins['510300']} / {starts.count} 胜 510300。
      两项都需过半。</p>
    <p>最大回撤 <b className={tone(base.drawdown)}>{pct(base.drawdown)}</b>，
      {fund} <b className={tone(fundDrawdown[fund])}>{pct(fundDrawdown[fund])}</b>。
      {pending.BALANCED > 0 && <span className="lh-warn">含压力情景有 {pending.BALANCED} 套账本存在估值或权益疑点。</span>}</p>
    <p>全期、双倍摩擦和晚一天成交都要分别超过两只基金。<strong>三段独立核算，未接入模拟或实盘。</strong></p>
  </section>;
}

type IncomeResponse = {
  status: 'READY' | 'NOT_RUN'; through: string; baseline?: string; styles?: string; incomeStrength?: IncomeReport;
};

function useIncome(report: Ready) {
  const [state, update] = useState<{ source?: Ready; data?: IncomeReport; error?: string }>({});
  useEffect(() => {
    if (!report.incomeDeferred || report.incomeStrength) {
      return;
    }
    const request = new AbortController();
    const timer = window.setTimeout(() => {
      request.abort();
      update({ source: report, error: '分红强度读取超时，请重新读取。' });
    }, 20000);
    readAlphaReport<IncomeResponse>({ mode: 'longHorizonIncome' }, request.signal).then(result => {
      if (request.signal.aborted) {
        return;
      }
      if (result?.status !== 'READY' || !result.incomeStrength || !report.styleFunds ||
          result.baseline !== report.digest || result.styles !== report.styleFunds.digest || result.through !== report.through) {
        throw new Error('分红强度的截止日、原研究或基金版本不匹配，请重新读取。');
      }
      update({ source: report, data: result.incomeStrength });
    }).catch(error => {
      if (!request.signal.aborted) {
        update({ source: report, error: error instanceof Error ? error.message : '分红强度暂时无法读取。' });
      }
    }).finally(() => window.clearTimeout(timer));
    return () => {
      request.abort();
      window.clearTimeout(timer);
    };
  }, [report]);
  if (!report.incomeDeferred || report.incomeStrength) {
    return { data: report.incomeStrength, error: report.incomeError, loading: false };
  }
  return state.source === report ? { ...state, loading: false } : { loading: true };
}

export function IncomeStudy({ report }: { report: Ready }) {
  const [era, setEra] = useState<Era>(() => {
    const value = new URLSearchParams(window.location.search).get('incomeEra');
    return eras.find(k => k === value) ?? 'latest';
  });
  const [rule, choose] = useState('BALANCED');
  const [tab, setTab] = useState(() => {
    const view = new URLSearchParams(window.location.search).get('incomeView');
    return view && Object.keys(tabs).includes(view) ? view : 'overview';
  });
  const navigate = (view: string, next: Era) => {
    if (report.incomeDeferred) {
      const url = new URL(window.location.href);
      url.searchParams.set('incomeView', view);
      url.searchParams.set('incomeEra', next);
      window.history.replaceState(window.history.state, '', url);
    }
    setTab(view);
    setEra(next);
  };
  const switchEra = (next: Era) => navigate(tab, next);
  const { data, error, loading } = useIncome(report);
  const valid = useMemo(() => data && validIncome(data), [data]);
  const participation = useMemo(() => valid && data && validParticipation(data) ? data.participation : undefined,
    [data, valid]);
  if (loading) {
    return <p role="status">正在核对三段行情、独立账本及估值诊断…</p>;
  }
  if (!data) {
    return error ? <p role="alert">{error}</p> : <p role="status">该截点没有已核验的分红强度研究。</p>;
  }
  if (!valid) {
    return <p role="alert">分红强度的区间、起点、收益或验收条件不一致，已暂停展示该研究。</p>;
  }
  const part = data.parts[era];
  const full = part.launches[0];
  const { fund } = periods[era];
  return <>
    <section className="lh-level">
      <div className="lh-picker">
        <nav aria-label="分红研究区间">{eras.map(e => <button type="button" key={e} aria-pressed={e === era}
          onClick={() => switchEra(e)}>{periods[e].label}</button>)}</nav>
        {tab !== 'starts' && tab !== 'timing' && tab !== 'participation' &&
          <select aria-label="分红组合规则" value={rule} onChange={e => choose(e.target.value)}>
          {Object.entries(incomeRules).map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select>}
        <nav aria-label="分红研究明细">{Object.entries(tabs).map(([id, label]) =>
          <button type="button" key={id} aria-pressed={tab === id} onClick={() => navigate(id, era)}>{label}</button>)}</nav>
      </div>
      {tab !== 'starts' && <div className="lh-line">
        <span>历史回测 · {full.start} 至 {full.end} · {full.days} 个交易日</span>
        <span>标准账 {money(data.cases.base.capital)} 元起步 · 收盘估值 · 基金 {fund} 与 510300</span>
        <span>{tab === 'timing' ? '三项等权 · 第 1 至 5 日开盘' : '月末打分 · 标准账次日开盘'} · 收益差用百分点</span>
      </div>}
    </section>
    {tab === 'overview' && <>
      <div className="lh-pair lh-q-pair">
        <Matrix {...{ data, era, rule, choose, switchEra }} /><Chart {...{ part, rule, fund }} />
      </div>
      <div className="lh-pair lh-q-pair"><Years {...{ part, rule, fund }} /><Decision data={data} era={era} /></div>
    </>}
    {tab === 'starts' && <CashLaunches key={era} initial={rule} initialKind="full"
      data={{ cases: data.cases, launches: part.launches, summary: part.summary.rolling }}
      quality={{ names: incomeRules, choose, earlyFund: fund }} />}
    {tab === 'windows' && <IncomeWindows {...{ data, era, rule, switchEra, participation }} />}
    {tab === 'participation' && (participation ? <ParticipationStudy data={participation} report={data} era={era} />
      : data.participationError || data.participation
        ? <p role="alert">{data.participationError ?? '行情参与的月份、归因或账户核对失败，原分红研究仍可查看。'}</p>
        : <p role="status">此截止日还没有经过核对的行情参与研究。</p>)}
    {tab === 'timing' && <IncomeTiming data={data} era={era} />}
    {tab === 'risk' && <IncomeRisks {...{ part, rule, fund }} />}
    {tab === 'evidence' && <IncomeEvidence {...{ data, era, rule }} />}
  </>;
}
