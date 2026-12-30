import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import {
  Calibration,
  Journal,
  type JournalEntry,
  type SignalOutcome,
  type SignalStudy,
} from './InvestmentSignals';
import { StyleScenario } from './StyleScenario';
import { LedgerFactorRisk } from './FactorRiskPanel';
import { PerformanceLedger } from './PerformanceLedger';
import { ReturnAttribution } from './ReturnAttribution';
import type { ClassicRecord } from './ClassicStrategies';
import type { PaperVersion } from './PaperLab';
import { DeskStudy, studyTitles, type DeskMode } from './DeskStudy';
import './PortfolioRiskCommand.css';

export const investmentTitles = {
  signals: '信号与衰减',
  opportunities: '投资机会与持仓',
  riskModel: '因子风险与压力',
  attribution: '收益归因',
} as const;
interface Snapshot {
  alphaResearch?: SignalStudy;
  investmentJournal?: JournalEntry[];
  signalOutcomes?: SignalOutcome[];
  history: ClassicRecord;
  stockNames?: Record<string, string>;
  days?: string[];
  day?: string;
}
function HistoricalDecisions({ history, name }: { history: ClassicRecord; name: (c: string) => string }) {
  const decisions = (history.decisions ?? []).filter((d) => !d.skipped),
    [at, setAt] = useState(''),
    [filter, setFilter] = useState('all');
  const d = decisions.find((v) => v.at === at) ?? decisions[decisions.length - 1];
  if (!d) {
    return <p>该版本没有归档逐股决策。</p>;
  }
  const plan = history.plans?.find((p) => p.at === d.at);
  const codes = [...new Set([...Object.keys(d.targets), ...Object.keys(plan?.legs ?? {}), ...d.base])];
  return (
    <section className="ds-panel">
      <header>
        <h4>历史规则的选股与调仓</h4>
        <select aria-label="历史配置时点" value={d.at} onChange={(e) => setAt(e.target.value)}>
          {decisions.map((v) => (
            <option key={v.at} value={v.at}>
              {v.at.slice(0, 16).replace('T', ' ')}
            </option>
          ))}
        </select>
      </header>
      <div className="ds-controls">
        <label>
          筛选
          <select value={filter} onChange={(e) => setFilter(e.target.value)}>
            <option value="all">整个股票池</option>
            <option value="target">目标持仓</option>
            <option value="watch">继续观察</option>
          </select>
        </label>
        <small>
          目标持仓 {Object.values(d.targets).filter((v) => v > 0).length} 只 · 候选 {d.candidates.length} 只 ·
          期末计划状态 {plan?.status ?? '—'}
        </small>
      </div>
      <div className="ds-scroll">
        <table>
          <thead>
            <tr>
              {['股票', '当时决策', '目标权重', '计划股数', '该计划末持股', '执行结果'].map((k) => (
                <th key={k}>{k}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {codes
              .filter(
                (c) => filter === 'all' || (filter === 'target' ? (d.targets[c] ?? 0) > 0 : !(d.targets[c] > 0))
              )
              .map((c) => {
                const leg = plan?.legs[c],
                  w = d.targets[c] ?? 0;
                return (
                  <tr key={c}>
                    <td>{name(c)}</td>
                    <td>
                      {w > 0 ? '目标持仓' : leg ? '调出' : d.candidates.includes(c) ? '候选观察' : '池内观察'}
                    </td>
                    <td>{(w * 100).toFixed(1)}%</td>
                    <td>{leg?.target ?? '—'}</td>
                    <td>{leg?.actual ?? '—'}</td>
                    <td>{leg?.reason ?? '—'}</td>
                  </tr>
                );
              })}
          </tbody>
        </table>
      </div>
    </section>
  );
}
export function InvestmentDesk({
  mode,
  versions,
  onCompare,
}: {
  mode: keyof typeof investmentTitles;
  versions: PaperVersion[];
  onCompare: (v: PaperVersion, q?: string) => void;
}) {
  const params = new URLSearchParams(window.location.search);
  const resume = params.get('quantTab') === mode;
  const [selected, setSelected] = useState(resume ? Number(params.get('deskVersion')) : 0);
  const [book, setBook] = useState<'HISTORY' | 'FORWARD'>(
    resume && params.get('deskLedger') === 'FORWARD' ? 'FORWARD' : 'HISTORY'
  );
  const [day, setDay] = useState(resume ? params.get('deskDate') || '' : '');
  const [source, setSource] = useState<'FORWARD' | 'HISTORY'>(
    resume && params.get('deskSource') === 'HISTORY' ? 'HISTORY' : 'FORWARD'
  );
  const version =
    versions.find((v) => v.id === selected) ??
    (mode === 'riskModel'
      ? versions[0]
      : versions.find((v) => v.spec.rule.kind === 'python' && v.spec.rule.recipe?.family.startsWith('AI_')) ??
        versions[0]);
  const id = version?.id;
  useEffect(() => {
    if (!id) {
      return;
    }
    const url = new URL(window.location.href);
    for (const key of [...url.searchParams.keys()].filter((k) => k.startsWith('desk'))) {
      url.searchParams.delete(key);
    }
    url.searchParams.set('deskVersion', String(id));
    if (mode === 'riskModel' || mode === 'attribution') {
      url.searchParams.set('deskLedger', book);
    }
    if (mode === 'opportunities') {
      url.searchParams.set('deskSource', source);
      if (day && source === 'FORWARD') {
        url.searchParams.set('deskDate', day);
      }
    }
    window.history.replaceState(window.history.state, '', url);
  }, [id, book, mode, day, source]);
  const classic = version?.spec.rule.kind === 'python' && version.spec.rule.executionVersion === 2;
  const needs = mode !== 'riskModel';
  const path = '/api/quant/paper/versions/' + id + (mode === 'opportunities' && day ? '?day=' + day : '');
  const [data, setData] = useState<{ path: string; value?: Snapshot; error?: string }>(),
    [attempt, retry] = useState(0);
  useEffect(() => {
    if (!needs || !id) {
      return;
    }
    const c = new AbortController();
    api<Snapshot>(path, { signal: c.signal })
      .then((value) => {
        if (!c.signal.aborted) {
          setData({ path, value });
        }
      })
      .catch((e) => {
        if (!c.signal.aborted) {
          setData({ path, error: e.message });
        }
      });
    return () => c.abort();
  }, [path, needs, id, attempt]);
  const snap = data?.path === path ? data.value : undefined,
    name = (c: string) => snap?.stockNames?.[c] || '待补名称';
  const kicker = mode === 'riskModel' ? 'FACTOR STRESS' : mode === 'signals' ? 'SIGNAL DECAY' : 'INVESTMENT DESK';
  const subtitle =
    mode === 'riskModel'
      ? '风格因子暴露分解、协方差压力测试与历史/前向账本对比'
      : '策略信号校准与历史/模拟调仓记录核验';
  return (
    <section className="desk-study">
      <header className="ds-heading">
        <div className="pr-heading-left">
          <div className="pr-heading-row">
            <span className="pr-kicker">{kicker}</span>
            <h3>{investmentTitles[mode]}</h3>
          </div>
          <p className="pr-heading-sub">{subtitle}</p>
        </div>
        <label>
          策略版本
          <select
            value={id ?? ''}
            onChange={(e) => {
              setSelected(+e.target.value);
              setDay('');
            }}
          >
            {versions.map((v) => (
              <option key={v.id} value={v.id}>
                #{v.id} · {v.spec.rule.name}
              </option>
            ))}
          </select>
        </label>
      </header>
      {!version ? (
        <p>该范围暂无策略版本。</p>
      ) : (
        <>
          {(mode === 'riskModel' || mode === 'attribution') && (
            <div className="ds-controls">
              <label>
                分析账本
                <select value={book} onChange={(e) => setBook(e.target.value as typeof book)}>
                  <option value="HISTORY">历史规则</option>
                  <option value="FORWARD">前向模拟</option>
                </select>
              </label>
            </div>
          )}
          {mode === 'riskModel' && (
            <>
              {book === 'HISTORY' && classic && <StyleScenario key={id} version={version.id} />}
              <LedgerFactorRisk version={version.id} source={book} />
            </>
          )}
          {needs &&
            !snap &&
            (data?.path === path && data.error ? (
              <div className="pr-alert-card" role="alert">
                <div className="pr-alert-copy">
                  <strong>版本记录读取失败</strong>
                  <small>{data.error}</small>
                </div>
                <button type="button" onClick={() => retry(attempt + 1)}>重试</button>
              </div>
            ) : (
              <p className="pr-loading-card" role="status">正在读取版本记录…</p>
            ))}
          {mode === 'signals' && snap && <Calibration key={id} study={snap.alphaResearch ?? {}} expanded />}
          {mode === 'opportunities' && snap && (
            <>
              <div className="ds-controls">
                <label>
                  决策来源
                  <select value={source} onChange={(e) => setSource(e.target.value as typeof source)}>
                    <option value="FORWARD">模拟账户观察</option>
                    <option value="HISTORY">历史规则调仓</option>
                  </select>
                </label>
                {source === 'FORWARD' && !!snap.days?.length && (
                  <label>
                    交易日
                    <select value={snap.day ?? ''} onChange={(e) => setDay(e.target.value)}>
                      {snap.days.map((v) => (
                        <option key={v}>{v}</option>
                      ))}
                    </select>
                  </label>
                )}
              </div>
              {source === 'HISTORY' ? (
                <HistoricalDecisions key={id} history={snap.history} name={name} />
              ) : (
                <>
                  <Journal
                    expanded
                    entries={snap.investmentJournal ?? []}
                    outcomes={snap.signalOutcomes ?? []}
                    name={name}
                  />
                  {!snap.investmentJournal?.length && (
                    <div>
                      <button onClick={() => setSource('HISTORY')}>查看本版本的历史调仓 ↗</button>
                    </div>
                  )}
                </>
              )}
            </>
          )}
          {mode === 'attribution' && snap && (
            <>
              <PerformanceLedger
                key={id + '-' + book}
                version={version.id}
                source={book}
                trades={book === 'HISTORY' ? snap.history.trades : undefined}
                stockNames={snap.stockNames}
              />
              {book === 'HISTORY' && classic && <StyleScenario key={id} version={version.id} attribution />}
              {book === 'HISTORY' && <ReturnAttribution version={version} onCompare={onCompare} />}
            </>
          )}
        </>
      )}
    </section>
  );
}
export function StudyClassroom({ versions }: { versions: PaperVersion[] }) {
  const saved = new URLSearchParams(window.location.search).get('deskLesson');
  const [mode, setMode] = useState<DeskMode>(
    saved && Object.prototype.hasOwnProperty.call(studyTitles, saved) ? (saved as DeskMode) : 'capacity'
  );
  function openLesson(next: DeskMode) {
    const url = new URL(window.location.href);
    for (const key of [...url.searchParams.keys()].filter((k) => k.startsWith('desk') && k !== 'deskVersion')) {
      url.searchParams.delete(key);
    }
    url.searchParams.set('deskLesson', next);
    window.history.replaceState(window.history.state, '', url);
    setMode(next);
  }
  return (
    <>
      <nav className="quant-desk-subnav" aria-label="教学案例">
        {(Object.keys(studyTitles) as DeskMode[]).map((k) => (
          <button aria-pressed={k === mode} onClick={() => openLesson(k)} key={k}>
            {studyTitles[k]}
          </button>
        ))}
      </nav>
      <DeskStudy mode={mode} versions={versions} key={mode} />
    </>
  );
}
