import { useMemo, useState } from 'react';
import { ExperimentReturnChart } from './ExperimentReturnChart';
import { ExecutionReview, PriorReview, ResearchNotes } from './LongHorizonDetails';
import { HorizonReview } from './HorizonReview';
import { HorizonStyles } from './HorizonStyles';
import { CashLaunches } from './CashLaunches';
import { CandidateValidation } from './CandidateValidation';
import { QualityGrowthStudy } from './QualityGrowthStudy';
import { EarlierStudy } from './EarlierStudy';
import { IncomeStudy } from './IncomeStudy';
import { EarningsStudy } from './EarningsStudy';
import { FactorStudies } from './FactorStudies';
import {
  money, pct, phases, points, ratio, recipes, signed, states, tone, useHorizonReport,
  type Evaluation, type Period, type Ready, type Rule, type Study,
} from './longHorizonReport';
import './LongHorizon.css';

type Selection = { rule: string; period: string; view: string; launch?: 'full' | 'holdout' };
type SetSelection = (change: Partial<Selection>) => void;
const pages = [['compare', '策略对照'], ['factors', '因子实验'], ['income', '分红强度'], ['earnings', '盈利扩散'],
  ['earlier', '跨期复验'], ['quality', '质量成长'],
  ['validation', '候选核验'], ['styles', '风格对照'],
  ['starts', '不同起点'], ['execution', '成交与压力测试'],
  ['review', '收益来源与复核'], ['archive', '原研究复盘'], ['notes', '资料与规则']];

function initial(snapshot?: Ready, initialView?: string): Selection {
  const url = new URLSearchParams(window.location.search);
  const view = url.get('horizonView') || initialView ||
    (snapshot?.incomeStrength ? 'income' : snapshot?.earlier ? 'earlier' : snapshot?.qualityGrowth ? 'quality' :
      snapshot?.earningsCheck ? 'validation' : 'compare');
  const launch = url.get('horizonLaunch');
  return {
    view: pages.some(([id]) => id === view) ? view : 'compare',
    launch: launch === 'full' || launch === 'holdout' ? launch : undefined,
    period: url.get('horizonPeriod') || 'holdout',
    rule: url.get('horizonRule') || 'L1',
  };
}

function PeriodSwitch({ study, selected, period, rule, choose }: {
  study: Study; selected: string; period: Period; rule: Rule; choose: SetSelection;
}) {
  const years = Object.keys(study.periods).filter(key => /^\d{4}$/.test(key));
  return <div className="lh-level">
    <div className="lh-picker">
      <select aria-label="选择研究策略" value={rule.key} onChange={e => choose({ rule: e.target.value })}>
        {study.strategies.map(r => <option key={r.key} value={r.key}>{r.name}</option>)}
      </select>
      <nav aria-label="回放区间">{[...Object.keys(phases), ...years].filter(key => study.periods[key]).map(key =>
        <button type="button" key={key} aria-pressed={key === selected} onClick={() => choose({ period: key })}>
          {phases[key] || key}
        </button>)}</nav>
    </div>
    <div className="lh-line">
      <span>{period.start} 至 {period.end} · {period.days} 个交易日 · 收盘估值</span>
      <span>初始本金 {money(study.capital)} 元 · 本段起点 {money(rule.windows[selected].opening)} 元</span>
      <span>沪深 300 <b className={tone(period.benchmark)}>{pct(period.benchmark)}</b> · 510300 含分配近似 <b className={tone(period.passive)}>{pct(period.passive)}</b></span>
    </div>
  </div>;
}

function YearMatrix({ study, current, active, choose }: {
  study: Study; current: string; active: string; choose: SetSelection;
}) {
  const [relative, setRelative] = useState(false);
  const years = Object.keys(study.periods).filter(key => /^\d{4}$/.test(key));
  const value = (item: Rule, key: string) => item.windows[key].net - (relative ? study.periods[key].benchmark : 0);
  const format = (n: number) => relative ? signed(n, 1) : pct(n, 1);
  return <section className="lh-panel lh-matrix">
    <header><h4>逐年表现</h4>
      <div className="lh-mode">
        <button type="button" aria-pressed={!relative} onClick={() => setRelative(false)}>净收益</button>
        <button type="button" aria-pressed={relative} onClick={() => setRelative(true)}>超沪深 300</button>
      </div>
    </header>
    <table aria-label="逐年策略表现"><thead><tr><th>策略</th>
      {years.map(year => <th key={year} aria-current={current === year ? 'true' : undefined}>{year}</th>)}
      <th>所选段</th>
    </tr></thead>
      <tbody>{study.strategies.map(rule => <tr key={rule.key} data-selected={active === rule.key}>
        <th scope="row"><button type="button" aria-pressed={active === rule.key} onClick={() => choose({ rule: rule.key })}>
          {rule.key.startsWith('L') && <small>{rule.key} </small>}{rule.name}
        </button></th>
        {years.map(year => {
          const n = value(rule, year);
          return <td key={year}>
            <button type="button" className={tone(n)} aria-label={rule.name + ' ' + year + ' 年 ' + format(n)}
              aria-pressed={active === rule.key && current === year}
              onClick={() => choose({ rule: rule.key, period: year })}>
              {format(n)}
            </button></td>;
        })}
        <td className={tone(value(rule, current))}>{format(value(rule, current))}</td>
      </tr>)}</tbody>
    </table>
    <p>{relative ? '收益差单位为百分点' : '收益已扣交易费用和滑点'} · 末年截至 {study.coverage.last}。点击格子切换年份与策略。</p>
  </section>;
}

function Chart({ study, rule, period, row }: { study: Study; rule: Rule; period: Period; row: Evaluation }) {
  const curve = useMemo(() => points(study, rule, period), [study, rule, period]);
  return <section className="lh-panel lh-chart">
    <dl className="lh-kpis">
      <div><dt>区间净收益</dt><dd className={tone(row.net)}>{pct(row.net)}</dd></div>
      <div><dt>超指数 · 百分点</dt><dd className={tone(row.net - period.benchmark)}>{signed(row.net - period.benchmark)}</dd></div>
      <div><dt>最大回撤</dt><dd className={tone(row.drawdown)}>{pct(row.drawdown)}</dd></div>
      <div><dt>平均股票仓位</dt><dd>{ratio(row.exposure)}</dd></div>
    </dl>
    <ExperimentReturnChart points={curve} capital={row.opening} name={rule.name}
      benchmarkLabel="沪深 300" controlLabel="510300 含分配近似" multiYear={period.days > 250} />
  </section>;
}

function Evidence({ rule, row, details }: { rule: Rule; row: Evaluation; details: () => void }) {
  const { test, status, rolling } = rule;
  const { matched } = row;
  return <div className="lh-pair">
    <section className="lh-panel">
      <header><h4>所选段 · {rule.name}</h4>
        <button type="button" onClick={details}>查看成本与成交 →</button></header>
      <p className="lh-highlight">{recipes[rule.key]}</p>
      {matched && <p>领先 {matched.count} 组配对中的 <strong>{matched.wins} 组</strong>，配对收益中位数 <b className={tone(matched.median)}>{pct(matched.median)}</b>。
        {matched.pending > 0 && '其中 ' + matched.pending + ' 组有待核事项。'}</p>}
      <p>成交 {row.fills} 笔，费用与滑点占期初资产 {ratio(row.costRate)}，平均持有 {row.averageHoldings.toFixed(1)} 只。</p>
      {row.pending > 0 && <p className="lh-warn">存在待核公司行为或估值缺口，详见成交明细。</p>}
    </section>
    <section className="lh-panel">
      <header><h4>固定留出检验 · 2025 年起</h4><strong className="lh-warn">{states[status.state]}</strong></header>
      {status.reasons.length > 0 && <p className="lh-highlight">{status.reasons.join('、')}。</p>}
      {test ? <p>相对 510300 含分配近似，{test.months} 个完整月。
        {test.mean != null && test.lower != null && test.upper != null && test.adjusted != null ?
          <>月均差 {signed(test.mean)} 个百分点，95% 区间 [{signed(test.lower)}, {signed(test.upper)}]，Holm 校正 p = {test.adjusted.toFixed(4)}。
            {status.significant ? '达到预设统计门槛。' : '正超额证据不足。'}</> :
          '完整月份或差异变化不足，暂不检验。'}</p> : <p>本组用于拆分规则效果，不参与四个候选的统计筛选。</p>}
      {rolling.worst && <p>全期滚动 12 个月中，{rolling.wins}/{rolling.count} 个窗口领先沪深 300，最差 {signed(rolling.worst.excess)} 个百分点，达到 +50 个百分点目标 {rolling.aboveGoal} 次。窗口重叠。</p>}
    </section>
  </div>;
}

function Review({ report, selection, choose }: { report: Ready; selection: Selection; choose: SetSelection }) {
  const { study } = report;
  const rule = study.strategies.find(item => item.key === selection.rule) || study.strategies[0];
  const active = Object.keys(study.periods).includes(selection.period) ? selection.period :
    study.periods.holdout ? 'holdout' : 'full';
  const period = study.periods[active];
  const row = rule.windows[active];
  if (selection.view === 'notes') {
    return <ResearchNotes report={report} />;
  }
  if (selection.view === 'quality') {
    return <QualityGrowthStudy report={report} />;
  }
  if (selection.view === 'earlier') {
    return <EarlierStudy report={report} />;
  }
  if (selection.view === 'income') {
    return <IncomeStudy report={report} />;
  }
  if (selection.view === 'earnings') {
    return <EarningsStudy report={report} />;
  }
  if (selection.view === 'factors') {
    return <FactorStudies report={report} />;
  }
  if (selection.view === 'validation') {
    return <CandidateValidation report={report} initialKind={selection.launch}
      open={(key, launch) => choose({ view: 'starts', rule: key, launch })} />;
  }
  if (selection.view === 'starts') {
    return report.cashStarts ? <CashLaunches data={report.cashStarts} initial={selection.rule} initialKind={selection.launch} /> :
      <p role="status">该截点缺少多起点复验，请查看已封存的连续账户。</p>;
  }
  return <>
    <PeriodSwitch study={study} selected={active} period={period} rule={rule} choose={choose} />
    {selection.view === 'styles' && <HorizonStyles report={report} rule={rule} active={active}
      choose={key => choose({ rule: key })} />}
    {selection.view === 'review' && <HorizonReview report={report} rule={rule} active={active} />}
    {selection.view === 'execution' && <ExecutionReview row={row} rule={rule} period={period} capital={study.capital} />}
    {selection.view === 'compare' && <>
      <div className="lh-pair">
        <YearMatrix study={study} current={active} active={rule.key} choose={choose} />
        <Chart key={active + rule.key} study={study} rule={rule} period={period} row={row} />
      </div>
      <Evidence rule={rule} row={row} details={() => choose({ view: 'execution' })} />
    </>}
  </>;
}

export function LongHorizon({ snapshot, initialView }: { snapshot?: Ready; initialView?: string }) {
  const [selection, select] = useState(() => initial(snapshot, initialView));
  const { report, reload, error, direct, version } = useHorizonReport(snapshot, selection.view);
  function choose(change: Partial<Selection>) {
    const next = { ...selection, ...change };
    const url = new URL(window.location.href);
    url.searchParams.set('horizonRule', next.rule);
    url.searchParams.set('horizonPeriod', next.period);
    url.searchParams.set('horizonView', next.view);
    if (next.launch) {
      url.searchParams.set('horizonLaunch', next.launch);
    }
    if (!snapshot) {
      window.history.replaceState(window.history.state, '', url);
    }
    select(next);
  }
  return <section className="long-horizon" aria-label="沪深跨年检验">
    <header className="lh-top">
      <h3>沪深跨年检验 <small>历史回放 · 独立研究</small></h3>
      <nav aria-label="跨年检验分页">{pages.map(([id, title]) =>
        <button type="button" key={id} onClick={() => choose({ view: id })}
          aria-pressed={(report?.status === 'NOT_RUN' ? 'archive' : selection.view) === id}
          disabled={report?.status === 'NOT_RUN' && id !== 'archive'}>{title}</button>)}</nav>
      {snapshot ? <small>离线快照 · {snapshot.through}</small> :
        <button type="button" onClick={reload} disabled={!direct && !error && !report}>重新读取</button>}
    </header>
    {error && <p role="alert">{error}</p>}
    {report?.status === 'READY' && report.study.version === 'cn-long-v1' &&
      <p className="lh-warn">正在查看分币取整修正前的历史档案。此版本不并入后续候选留样。</p>}
    {report?.status === 'READY' && report.supplementError && <p role="alert">{report.supplementError}</p>}
    {report?.status === 'READY' && report.styleError && <p role="alert">{report.styleError}</p>}
    {report?.status === 'READY' && report.startsError && <p role="alert">{report.startsError}</p>}
    {report?.status === 'READY' && report.qualityError && <p role="alert">{report.qualityError}</p>}
    {direct && <FactorStudies key={version} />}
    {!direct && !error && !report && <p role="status">正在核验研究档案与每日账本…</p>}
    {report?.status === 'NOT_RUN' && <p role="status">截至 {report.through} 的完整回放尚未封存，先展示原研究记录。资料不齐时不计算跨年收益。</p>}
    {report && (selection.view === 'archive' || report.status === 'NOT_RUN'
      ? report.archive && <PriorReview data={report.archive} /> : <Review report={report} selection={selection} choose={choose} />)}
  </section>;
}
