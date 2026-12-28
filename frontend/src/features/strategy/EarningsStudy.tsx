import { useEffect, useMemo, useState } from 'react';
import { readAlphaReport } from './alphaReportRead';
import { EarningsChecks } from './EarningsChecks';
import { EarningsLimits } from './EarningsLimits';
import { EarningsMonths } from './EarningsMonths';
import { EarningsReturns } from './EarningsReturns';
import { cases, eras, names, rules, scenarios, type EarningsReport, type Era, type Rule, type Scenario } from './earningsReport';
import { validEarnings } from './earningsValidation';
import { pct, signed, tone, type Ready } from './longHorizonReport';
import './EarningsStudy.css';

type Response = {
  status: 'READY' | 'NOT_RUN'; through: string; baseline?: string; styles?: string; earningsBreadth?: EarningsReport;
};
const tabs = { compare: '收益与回撤', months: '月度选股', evidence: '检验与归因', limits: '限制对照' };
const eraNames = { middle: '2019–2021', latest: '2022–2026' };

function useEarnings(report: Ready) {
  const [state, update] = useState<{ source?: Ready; data?: EarningsReport; error?: string }>({});
  const deferred = report.earningsBreadthDeferred && !report.earningsBreadth;
  useEffect(() => {
    if (!deferred) {
      return;
    }
    const request = new AbortController();
    const timer = window.setTimeout(() => {
      request.abort();
      update({ source: report, error: '读取盈利扩散超时，请重新读取。' });
    }, 20000);
    readAlphaReport<Response>({ mode: 'longHorizonEarnings' }, request.signal).then(result => {
      if (request.signal.aborted) {
        return;
      }
      if (result?.status !== 'READY' || !result.earningsBreadth || !report.styleFunds ||
          result.baseline !== report.digest || result.styles !== report.styleFunds.digest || result.through !== report.through) {
        throw new Error('盈利扩散与当前回放或参照版本不符，请重新读取。');
      }
      update({ source: report, data: result.earningsBreadth });
    }).catch(error => {
      if (!request.signal.aborted) {
        update({ source: report, error: error instanceof Error ? error.message : '盈利扩散暂时无法读取。' });
      }
    }).finally(() => window.clearTimeout(timer));
    return () => {
      request.abort();
      window.clearTimeout(timer);
    };
  }, [deferred, report]);
  return deferred ? (state.source === report ? state : { loading: true }) :
    { data: report.earningsBreadth, error: report.earningsBreadthError };
}

function Review({ data }: { data: EarningsReport }) {
  const [era, select] = useState<Era>('latest');
  const [rule, choose] = useState<Rule>('DUAL');
  const [scenario, setScenario] = useState<Scenario>('base');
  const [tab, switchTab] = useState<keyof typeof tabs>(() =>
    new URLSearchParams(window.location.search).get('earningsView') === 'limits' ? 'limits' : 'compare');
  const p = data.parts[era];
  const c = tab === 'compare' || tab === 'limits' ? scenario : 'base';
  const row = p.full[rule][c];
  const gap = row.net - p.full.BALANCED[c].net;
  const passed = Object.values(p.gates).filter(Boolean).length;
  return <div className="eb-study">
    <section className="lh-level">
      <div className="lh-picker">
        <h4>盈利加速与行业扩散</h4>
        <nav aria-label="盈利研究区间">{eras.map(k =>
          <button type="button" key={k} onClick={() => select(k)} aria-pressed={k === era}>{eraNames[k]}</button>)}</nav>
        <nav aria-label="盈利研究内容">{(Object.keys(tabs) as (keyof typeof tabs)[]).map(k =>
          <button type="button" key={k} onClick={() => switchTab(k)} aria-pressed={k === tab}>{tabs[k]}</button>)}</nav>
        {tab === 'limits' ? <span className="lh-warn">事后研究 · 不参与策略升级</span> :
        <span className={data.advance ? 'eb-ok' : 'lh-warn'}>
          主组本段通过 {passed} / 12 · {data.advance ? '可用新数据复验' : '未通过升级条件'}
        </span>}
      </div>
      <div className="eb-controls">
        {tab !== 'limits' && <select aria-label="盈利研究规则" value={rule} onChange={e => choose(e.target.value as Rule)}>
          {rules.map(k => <option key={k} value={k}>{names[k]}{k === 'DUAL' ? ' · 主组' : ''}</option>)}
        </select>}
        {tab === 'compare' || tab === 'limits' ? <select aria-label="盈利交易情景" value={c}
          onChange={e => setScenario(e.target.value as Scenario)}>
          {scenarios.map(k => <option key={k} value={k}>{cases[k]}</option>)}
        </select> : <span>{cases.base}</span>}
        <span>{p.start} 至 {p.end} 收盘 · {p.days} 个交易日</span>
        {tab !== 'limits' && <>
          <span>净收益 <b className={tone(row.net)}>{pct(row.net)}</b></span>
          <span>较原组 <b className={tone(gap)}>{signed(gap)} 点</b></span>
        </>}
        <span>沪深 300 <b className={tone(p.references['000300'].net)}>{pct(p.references['000300'].net)}</b></span>
      </div>
    </section>
    {tab === 'compare' && <EarningsReturns data={data} p={p} rule={rule} choose={choose}
      scenario={scenario} setScenario={setScenario} />}
    {tab === 'months' && <EarningsMonths key={era} p={p} rule={rule} choose={choose} />}
    {tab === 'evidence' && <EarningsChecks p={p} data={data} rule={rule} />}
    {tab === 'limits' && <EarningsLimits data={data} era={era} scenario={scenario} />}
  </div>;
}

export function EarningsStudy({ report }: { report: Ready }) {
  const result = useEarnings(report);
  const data = 'data' in result ? result.data : undefined;
  const valid = useMemo(() => data && validEarnings(data, report.through), [data, report.through]);
  if ('loading' in result) {
    return <p role="status">正在核对盈利组合、国证行业名单和历史账本…</p>;
  }
  if (result.error) {
    return <p role="alert">{result.error}</p>;
  }
  if (!data) {
    return <p role="status">当前档案未包含盈利扩散，其他策略仍可查阅。</p>;
  }
  if (!valid) {
    return <p role="alert">盈利扩散的月份、账户或检验条件与归档不一致，已暂停显示此项研究。</p>;
  }
  return <Review data={data} />;
}
