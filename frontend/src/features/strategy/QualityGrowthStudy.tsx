import { useMemo, useState } from 'react';
import { CashLaunches } from './CashLaunches';
import { ExperimentReturnChart } from './ExperimentReturnChart';
import { QualityEvidence } from './QualityEvidence';
import { money, pct, ratio, signed, tone, type CashStarts, type Ready } from './longHorizonReport';
import { CoverageEffect, QualityChanges } from './QualityChanges';
import {
  allNames, followupNames, gateLabels, pairedStarts, qualityNames, supplemental, validAttribution, validFollowup,
  validQuality, validStress, type QualityGrowth,
} from './qualityGrowthReport';

const methods: Record<string, string> = {
  REPORT: '原组合占 2/3，合并财报的营收增长、盈利改善、净利率与经营现金流率等权占 1/3。',
  NO_CASH: '保留相同财务样本。去掉经营现金流率，另外三项等权，其余设置不变。',
  DIRECT: '低下行与少跳涨占一半，财报质量成长占一半，不使用盈价比排名。',
  RECENT: '质量项改用上月和前十三个月末的估值反推。估算盈利口径可能与合并净利润不同。',
  LAGGED: '两个估算截面都再往前移一个月，检验估值时间差对排序的影响。',
  LOCK: '缺少完整财务指标的股票保留原名次，只有数据可比的股票在剩余名次中按质量成长重排。',
  LOCK_NO_CASH: '同样保留缺数股票原名次，可比股票按去掉现金流的质量成长分重排。',
  CASH_VETO: '保留原组合排序，仅排除财务数据完整、滚动净利润为正且同期经营现金流非正的公司。',
};
const pages = { returns: '收益与回撤', launches: '起点与成本', changes: '换股归因', checks: '统计与财报' };

function Paths({ data, report, rule }: { data: QualityGrowth; report: Ready; rule: string }) {
  const { capital, dates } = report.study;
  const fund = report.styleFunds!.curves['512890'];
  const points = useMemo(() => dates.map((at, i) => ({
    at, equity: data.curves[rule][i], control: data.curves.EP_ONLY[i], benchmark: capital * fund[i] / fund[0],
  })), [data, dates, capital, fund, rule]);
  return <section className="lh-panel lh-chart">
    <header><h4>{allNames[rule]} · 累计收益</h4><span>逐日收盘 · 512890 含分配近似</span></header>
    <ExperimentReturnChart key={rule} name={allNames[rule]} points={points} capital={capital}
      controlLabel="原组合" benchmarkLabel="512890" multiYear />
  </section>;
}

function Results({ data, original, rule, choose, inspect }: {
  data: QualityGrowth; original: CashStarts; rule: string; choose: (id: string) => void; inspect?: () => void;
}) {
  const [full, restart] = data.launches;
  const old = original.launches[0].accounts.EP_ONLY.base;
  const fund = original.launches[0].references['512890'];
  const stats = data.summary.rolling[rule].base;
  const extra = rule in followupNames;
  return <section className="lh-panel lh-q-table">
    <header><h4>{extra ? '三组补充检验' : '五组固定规则'}</h4><span>扣费累计 · 收益差为百分点</span></header>
    <table aria-label="质量成长规则对照">
      <thead><tr><th>选中规则</th><th>净收益</th><th>最大回撤</th><th>比原组合</th><th>比基金</th><th>近期重启</th></tr></thead>
      <tbody>{Object.entries(extra ? followupNames : qualityNames).map(([key, label]) => {
        const v = full.accounts[key].base;
        return <tr key={key} data-active={rule === key}>
          <th scope="row"><button type="button" onClick={() => choose(key)} aria-pressed={key === rule}>{label}</button></th>
          {[v.net, v.drawdown, v.net - old.net, v.net - fund, restart.accounts[key].base.net].map((n, i) =>
            <td key={i} className={tone(n)}>{i === 2 || i === 3 ? signed(n) : pct(n)}</td>)}
        </tr>;
      })}</tbody>
    </table>
    <p>{methods[rule]}</p>
    <p>从 {restart.start} 空仓重启，原组合 <b className={tone(original.launches[1].accounts.EP_ONLY.base.net)}>
      {pct(original.launches[1].accounts.EP_ONLY.base.net)}</b>，基金 <b className={tone(original.launches[1].references['512890'])}>
      {pct(original.launches[1].references['512890'])}</b>。此段历史已用于研究。</p>
    <p>持有一年，{stats.count} 个重叠起点中 {stats.losses} 个亏损，{stats.wins.EP_ONLY} 个领先原组合，
      {stats.wins['512890']} 个领先基金。</p>
    {extra && <p className="lh-warn">看过首轮收益后追加的诊断，不能当作独立验证。</p>}
    {inspect && <p><button type="button" onClick={inspect}>查看剔除前三只股票后的配对重跑</button></p>}
    {(full.accounts[rule].base.pending > 0 || restart.accounts[rule].base.pending > 0 || stats.pending > 0) &&
      <p className="lh-warn">存在待核账务，收益仅供排查。</p>}
  </section>;
}

function ByYear({ data, rule }: { data: QualityGrowth; rule: string }) {
  const [omit, setOmit] = useState(false);
  return <section className="lh-panel lh-q-table">
    <header><h4>{allNames[rule]} · 单年影响</h4>
      <div className="lh-mode">
        <button type="button" aria-pressed={!omit} onClick={() => setOmit(false)}>逐年收益</button>
        <button type="button" aria-pressed={omit} onClick={() => setOmit(true)}>剔除该年</button>
      </div>
    </header>
    <table aria-label="年度依赖复核">
      <thead><tr><th>{omit ? '剔除' : '年份'}</th><th>所选规则</th><th>原组合</th><th>512890</th>
        <th>比原组合</th><th>比基金</th></tr></thead>
      <tbody>{data.years.map(row => {
        const rates = omit ? row.omitted : row.nets;
        const n = rates[rule];
        return <tr key={row.year}>
          <th scope="row">{row.year}</th>
          {[n, rates.EP_ONLY, rates['512890'], n - rates.EP_ONLY, n - rates['512890']].map((v, i) =>
            <td key={i} className={tone(v)}>{i < 3 ? pct(v) : signed(v)}</td>)}
        </tr>;
      })}</tbody>
    </table>
    <p>{omit ? '去掉左列年度，将其余年份的连续账户收益复合。' : '连续账户保留跨年仓位，末年只统计到截止日。'}
      收益差为百分点。</p>
  </section>;
}

function Decision({ data }: { data: QualityGrowth }) {
  const { summary, comparison } = data;
  const tests = ['REPORT-EP_ONLY', 'REPORT-512890'].map(key => comparison.tests[key]);
  const significant = tests.every(t => t.adjusted != null && t.adjusted < .05 && t.mean != null && t.mean > 0);
  const original = tests[0];
  const worse = original.adjusted != null && original.adjusted < .05 && original.mean != null && original.mean < 0;
  return <section className="lh-panel">
    <header><h4>主假设 · 财报质量成长</h4>
      <span className={summary.eligible ? '' : 'lh-warn'}>{summary.eligible ? '可另做前向观察' : '未通过观察门槛'}</span>
    </header>
    <div className="lh-q-checks">{Object.entries(gateLabels).map(([id, label]) =>
      <div key={id}><span>{label}</span><b className={summary.gates[id] ? '' : 'lh-warn'}>
        {summary.gates[id] ? '通过' : '未过'}</b></div>)}</div>
    <p>主假设固定。收益门槛同时对比原组合和 512890，回撤只比原组合。其余四组用于解释差异。</p>
    <p>{comparison.months} 个完整月，12 项比较统一校正。
      {worse ? '主规则月均跑输原组合 ' + Math.abs(original.mean! * 100).toFixed(2) + ' 个百分点，差异显著。' :
        significant ? '主假设对两项参照的月均差均显著为正。' : '没有足够证据确认主假设对两项参照均有正增益。'}
      历史回放不计入前向样本。</p>
  </section>;
}

export function QualityGrowthStudy({ report }: { report: Ready }) {
  const [selected, choose] = useState('REPORT');
  const [view, open] = useState('returns');
  const { qualityGrowth: main, cashStarts: original } = report;
  if (!main || !original) {
    return report.qualityError ? null : <p role="status">该历史截点没有已核验的质量成长研究。</p>;
  }
  if (!validQuality(main, original, report)) {
    return <p role="alert">质量成长日期、账户或财务覆盖不一致，已暂停展示该项。</p>;
  }
  const hasExtra = validFollowup(main, original, report);
  const hasBreakdown = hasExtra && validAttribution(main);
  const stress = hasBreakdown && validStress(main) ? main.cashStress : undefined;
  const page = view === 'changes' && !hasBreakdown ? 'returns' : view;
  const extra = hasExtra && selected in followupNames;
  const rule = !extra && selected in followupNames ? 'REPORT' : selected;
  const data = extra ? supplemental(main) : main;
  const names = extra ? followupNames : qualityNames;
  const full = original.launches[0];
  return <>
    {main.diagnosticError && <p role="alert">{main.diagnosticError}</p>}
    {((main.followup && !hasExtra) || (main.attribution && !hasBreakdown) || (main.cashStress && !stress)) &&
      <p role="alert">补充检验、逐股损益或配对重跑无法对上原始账本，已隐藏不一致的结果。</p>}
    <section className="lh-level lh-quality">
      <div className="lh-picker">
        {hasExtra && <nav aria-label="质量研究批次">
          <button type="button" aria-pressed={!extra} onClick={() => choose('REPORT')}>首轮五组</button>
          <button type="button" aria-pressed={extra} onClick={() => choose('LOCK')}>补充三组</button>
        </nav>}
        <nav aria-label="质量成长分页">{Object.entries(pages).filter(([k]) => k !== 'changes' || hasBreakdown).map(([key, title]) =>
          <button type="button" key={key} aria-pressed={page === key} onClick={() => open(key)}>{title}</button>)}</nav>
        {(page === 'checks' || page === 'changes') && <select aria-label="质量成长检验规则" value={rule} onChange={e => choose(e.target.value)}>
          {Object.entries(names).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>}
        <small>沪深 A 股 · 事后研究 · {main.cashReview ? '已核对两份特别分红' : '初算，尚未核对特别分红'}</small>
      </div>
      {page !== 'launches' && <div className="lh-line">
        <span>{allNames[rule]} · {full.start} 至 {full.end} 收盘 · 本金 {money(report.study.capital)} 元</span>
        <span>原组合（低波动加盈价比） <b className={tone(full.accounts.EP_ONLY.base.net)}>{pct(full.accounts.EP_ONLY.base.net)}</b>
          {' '}· 512890 红利低波 <b className={tone(full.references['512890'])}>{pct(full.references['512890'])}</b></span>
        <span>共同覆盖 {ratio(data.summary.coverage.matched / data.summary.coverage.eligible)}</span>
      </div>}
    </section>
    {page === 'returns' && <div className="lh-pair lh-q-pair">
      <Results data={data} original={original} rule={rule} choose={choose}
        inspect={rule === 'CASH_VETO' && stress ? () => open('changes') : undefined} />
      <Paths data={data} report={report} rule={rule} />
      <ByYear data={data} rule={rule} />
      {extra ? <CoverageEffect data={main} rule={rule} /> : <Decision data={data} />}
    </div>}
    {page === 'launches' && <CashLaunches key={data.digest} data={pairedStarts(data, original)} initial={rule} initialKind="full"
      quality={{ names, choose }} />}
    {page === 'changes' && <QualityChanges data={main} rule={rule} original={original} stress={stress} />}
    {page === 'checks' && <QualityEvidence data={data} rule={rule} />}
  </>;
}
