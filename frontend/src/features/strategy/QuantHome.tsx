import { useEffect, useState, type ReactNode } from 'react';
import { lifecycleLabel, type PaperVersion } from './PaperLab';
import { ExperimentReturnChart } from './ExperimentReturnChart';
import { DayLesson, type ReadyLedger } from './PerformanceLedger';
import { DeskAccounts, DeskMarkets } from './DeskMonitors';
import { alignedLedgers, amount, featured, frequency, ledgerCurve, listedBacktest, pct, type DeskPair } from './deskPerformance';
import './QuantHome.css';
import './QuantDesk.css';

function versionLabel(v: PaperVersion) {
  return '#' + v.id + ' · ' + v.spec.rule.name + (frequency(v) ? ' · ' + frequency(v) : '');
}

function Figures({ ledger }: { ledger?: ReadyLedger }) {
  const rows = [
    { label: '区间净损益', value: amount(ledger?.net ?? null, true), unit: '元', sign: ledger?.net },
    { label: '相对沪深300', value: amount(ledger?.gap ?? null, true), unit: '元', sign: ledger?.gap },
    { label: '收盘最大回撤', value: ledger ? pct(-ledger.maxDrawdown) : '—' },
    { label: '区间交易费用', value: amount(ledger?.fees ?? null), unit: '元' },
  ];
  return <dl className="qd-figures">{rows.map(row => <div key={row.label}><dt>{row.label}</dt>
    <dd data-sign={Math.sign(row.sign ?? 0)}>{row.value}{row.unit && <small>{row.unit}</small>}</dd></div>)}</dl>;
}

function CompareTable({ main, reference, current, base, onOpen }: {
  main: PaperVersion; reference?: PaperVersion; current: ReadyLedger; base?: ReadyLedger; onOpen: (id: number) => void;
}) {
  const rows = [{ version: main, result: current }, ...(reference && base ? [{ version: reference, result: base }] : [])];
  return <section className="qd-panel qd-table"><header className="qd-panel-head"><h4>实验对照</h4>
    <small>{current.start} — {current.end} · 收盘至收盘</small></header>
    <table><thead><tr>{['实验', '扣费收益率', '净损益 / 元', '沪深300 / 元¹', '交易费用 / 元', '最大回撤'].map(title => <th key={title}>{title}</th>)}</tr></thead>
      <tbody>{rows.map(({ version, result }, i) => <tr key={version.id}><th scope="row"><button onClick={() => onOpen(version.id)}>
        <i data-base={i === 1}/><span>#{version.id}</span> {frequency(version) || version.spec.rule.name} ↗</button></th>
        <td data-sign={Math.sign(result.net)}>{pct(result.net / result.opening)}</td>
        <td>{amount(result.net, true)}</td><td>{amount(result.market, true)}</td><td>{amount(result.fees)}</td><td>{pct(-result.maxDrawdown)}</td></tr>)}</tbody>
    </table><small>¹ 用各实验期初权益持有沪深300的同期损益。</small></section>;
}

function DayStrip({ current, id }: { current: ReadyLedger; id: number }) {
  const [selected, setSelected] = useState(current.end);
  const entry = current.rows.find(row => row.end === selected) ?? current.rows[current.rows.length - 1];
  if (!entry) {
    return null;
  }
  const largest = Math.max(0.01, ...current.rows.map(r => Math.abs(r.net)));
  const path = '/api/quant/paper/versions/' + id + '/performance-ledger/lesson?source=HISTORY&start=' +
    current.start + '&end=' + current.end + '&day=' + entry.end;
  return <section className="qd-panel qd-days"><header className="qd-panel-head"><h4>逐段损益</h4>
    <small>#{id} · 点击柱线查看两次收盘间的变化</small></header>
    <div className="qd-bars">{current.rows.map(r => <button key={r.end} aria-label={r.end + ' 损益 ' + amount(r.net, true) + ' 元'}
      aria-pressed={r.end === entry.end} onClick={() => setSelected(r.end)} title={r.end + '　' + amount(r.net, true) + ' 元'}>
      <i data-loss={r.net < 0} style={{ height: Math.max(2, Math.abs(r.net) / largest * 45) + '%' }}/></button>)}</div>
    <div className="qd-day-info"><time>{entry.start.slice(5)} → {entry.end.slice(5)}</time>
      <span>净损益 <b data-sign={Math.sign(entry.net)}>{amount(entry.net, true)} 元</b></span>
      <span>费用 <b>{amount(entry.fees)} 元</b></span><span>成交 <b>{entry.fills ?? '—'} 笔</b></span></div>
    <DayLesson key={path} path={path}/></section>;
}

export function QuantHome({ research, catalog, dailyCount, dailyStrategies, onBuild, onFactors, onAI, onAccount, onVersion, onLab, onAttribution, onLearning }: {
  research?: ReactNode; catalog: { rows: PaperVersion[]; loading: boolean; error: string; refresh: () => void }; dailyCount: number; dailyStrategies: number;
  onBuild: () => void; onFactors: () => void; onAI: () => void; onAccount: (id: number, day?: string) => void; onAttribution: (id: number) => void;
  onLearning: () => void; onVersion: (id: number) => void; onLab: () => void;
}) {
  const [selected, select] = useState<number>();
  const [baseChoice, selectBase] = useState<number>();
  const [revision, retry] = useState(0);
  const backtests = catalog.rows.filter(listedBacktest);
  const version = backtests.find(v => v.id === selected) ?? featured(backtests);
  const baseVersion = backtests.find(v => v.id === (baseChoice ?? version?.comparisonId) && v.id !== version?.id);
  const accounts = catalog.rows.filter(v => lifecycleLabel(v) === '模拟中');
  const [record, setRecord] = useState<{ key: string; pair?: DeskPair; error?: string }>();
  const id = version?.id, baseId = baseVersion?.id;
  const key = [id, baseId, revision].join('/');
  useEffect(() => {
    if (!id) {
      return;
    }
    const ctrl = new AbortController();
    alignedLedgers(id, baseId, ctrl.signal).then(pair => {
      if (!ctrl.signal.aborted) {
        setRecord({ key, pair });
      }
    }).catch(err => {
      if (!ctrl.signal.aborted) {
        setRecord({ key, error: err instanceof Error ? err.message : '账本读取失败' });
      }
    });
    return () => ctrl.abort();
  }, [id, baseId, key]);
  const result = record?.key === key ? record : undefined;
  const current = result?.pair?.current, base = result?.pair?.base;
  const diff = base && current && Math.abs(current.opening - base.opening) < .005 ? current.net - base.net : null;
  const saved = diff !== null && base?.fees != null && current?.fees != null ? base.fees - current.fees : null;
  const counts = [['策略版本', catalog.rows.length + dailyStrategies], ['历史实验', backtests.length + dailyCount], ['运行账户', accounts.length]];
  const actions: [string, () => void][] = [['构建策略', onBuild], ['研究因子', onFactors],
    ['AI 写策略', onAI], ['量化学习', onLearning], ['实验档案', onLab]];
  if (version) {
    actions.push(['收益归因', () => onAttribution(version.id)]);
  }
  return <div className="quant-desk">
    <header className="qd-heading"><h3>研究总览</h3><div>{counts.map(([label, n]) => <span key={label}>{label}<b>{catalog.loading || catalog.error ? '—' : n}</b></span>)}</div></header>
    {catalog.error && <p role="alert">{catalog.error} <button onClick={catalog.refresh}>重新读取</button></p>}
    <div className="qd-layout"><div className="qd-analysis">
      <section className="qd-panel qd-focus">
        <header className="qd-panel-head"><h4>历史回测</h4><span className="qd-range">{current ? current.start + ' — ' + current.end : '收盘账本'}</span></header>
        <div className="qd-focus-title"><h4>{version?.spec.rule.name ?? '实验表现'}</h4>{version && <button onClick={() => onVersion(version.id)}>回测详情 ↗</button>}</div>
        {version && <div className="qd-selectors"><label>主实验<select aria-label="切换回测实验" value={version.id} onChange={e => { select(Number(e.target.value)); selectBase(undefined); }}>
          {backtests.map(v => <option key={v.id} value={v.id}>{versionLabel(v)}</option>)}</select></label>
          <label>对照<select aria-label="切换对照实验" value={baseId ?? 0} onChange={e => selectBase(Number(e.target.value))}><option value={0}>仅看主实验</option>
            {backtests.filter(v => v.id !== id).map(v => <option key={v.id} value={v.id}>{versionLabel(v)}</option>)}</select></label></div>}
        <Figures ledger={current}/>
        {current && version ? <ExperimentReturnChart key={key} points={ledgerCurve(current)} capital={current.opening}
          name={'#' + id + ' ' + (frequency(version) || '主实验')} benchmarkLabel="沪深300"
          base={base && baseVersion ? { curve: ledgerCurve(base), capital: base.opening, name: '#' + baseId + ' ' + (frequency(baseVersion) || '对照') } : undefined}/>
          : <p className="qd-empty" role="status">{result?.error || result?.pair?.notice || (version || catalog.loading ? '正在读取收盘账本…' : '暂无回测记录')}</p>}
        {current && result?.pair?.notice && <p className="qd-empty">{result.pair.notice}</p>}
        {(result?.error || (baseVersion && !base && result?.pair)) && <button onClick={() => retry(n => n + 1)}>重读账本</button>}
        {current && base && <div className="qd-finding"><div><small>较对照实验 · 扣费后</small><strong data-sign={Math.sign(diff ?? current.net / current.opening - base.net / base.opening)}>
          {diff === null ? ((current.net / current.opening - base.net / base.opening) * 100).toFixed(2) + ' 个百分点' : amount(diff, true) + ' 元'}</strong></div>
          <p>{saved !== null && diff !== null ? <>费用差贡献 <b>{amount(saved, true)} 元</b>，扣费前损益差 <b>{amount(diff - saved, true)} 元</b>。</> : '各组收益率以各自期初收盘权益计算。'}
            {current.net < 0 && base.net < 0 && '两组在该区间均亏损。'}</p></div>}
      </section>
      {current && version && <><CompareTable main={version} reference={baseVersion} current={current} base={base} onOpen={onVersion}/>
        <DayStrip key={key} current={current} id={version.id}/></>}
    </div><aside className="qd-sidebar">
      <DeskAccounts accounts={accounts} loading={catalog.loading} error={catalog.error} onOpen={onAccount}/>
      <DeskMarkets/>
      <section className="qd-panel qd-quick"><header className="qd-panel-head"><h4>研究工具</h4></header>
        <div>{actions.map(([label, action]) =>
          <button key={label} onClick={action}>{label} <span>↗</span></button>)}</div></section>
    </aside></div>
    {research}
  </div>;
}
