import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import { CostDecisions, CostEffect, PersonalCosts } from './PersonalCosts';
import { PersonalPortfolio, ProfileEditor } from './PersonalPortfolio';
import { boards, cash, rate, signed, type Action, type Job, type Phase, type Sample, type Snapshot } from './personalResearchTypes';
import { FrozenBrief, PersonalValidation } from './PersonalValidation';
import { TerminalSeries } from './TerminalSeries';
import { TradeReview } from './TradeReview';
import './PersonalResearch.css';

const endpoint = '/api/quant/paper/versions/desk-studies';
const pages = ['研究对照', '持续验证', '统一组合', '个人画像'] as const;
const kinds = { ADAPT: '原版适配', INDEPENDENT: '低换手专项', ASTRA: 'Astra 专项', LOTS: '整手预算专项', COST: '交易成本实验' };
const state = (j: Job) => j.state === 'DONE' ? '已完成' : j.state === 'FAILED' ? '失败' : j.state === 'QUEUED' ? '排队中' : '研究中';

function Comparison({ sample }: { sample: Sample }) {
  const [cursor, pick] = useState(sample.series.length - 1);
  const { strategy, control, benchmark, series, audit, reference } = sample;
  return <>
    <div className="pr-metrics">
      <div>{sample.experiment ? '成本实验扣费' : '个人版扣费'}<b className={!strategy.net ? '' : strategy.net > 0 ? 'positive' : 'negative'}>{signed(strategy.net)}</b></div>
      <div>{sample.experiment ? '原策略扣费' : '同条件对照'}<b className={!control.net ? '' : control.net > 0 ? 'positive' : 'negative'}>{signed(control.net)}</b></div>
      <div>沪深 300<b className={!benchmark ? '' : benchmark > 0 ? 'positive' : 'negative'}>{signed(benchmark)}</b></div>
      <div>最大回撤<b className={strategy.maximumDrawdown ? 'negative' : ''}>{signed(strategy.maximumDrawdown == null ? null : -strategy.maximumDrawdown)}</b></div>
      <div>税费 / 元<b>{cash(strategy.fees)}</b></div>
    </div>
    {sample.experiment && <CostEffect result={sample.experiment} />}
    <TerminalSeries labels={series.map(point => point[0])} selected={cursor} onPick={pick}
      title="历史扣费收益 · 收盘估值" format={signed} baseline={0} height={172}
      lines={[
        { name: sample.experiment ? '成本实验' : '个人版', color: 'var(--st-cyan)', values: series.map(r => r[1]), area: true },
        { name: sample.experiment ? '原主策略' : '同条件对照', color: 'var(--st-indigo)', values: series.map(r => r[2]) },
        { name: '沪深 300', color: 'var(--st-muted)', values: series.map(r => r[3]), dashed: true },
      ]} />
    <div className="pr-line">
      <strong>选股范围 · 股日</strong><span>信号候选 {audit.observed}</span>
      <span>权限内 {audit.permitted}</span><span>整手预筛后 {audit.eligible}</span>
      <small>实持可保留，成交以开盘为准</small>
    </div>
    {strategy.meanDeviation != null && control.meanDeviation != null && <div className="pr-line">
      <strong>平均目标偏离</strong>
      <span>个人版 {rate(strategy.meanDeviation)}</span><span>对照 {rate(control.meanDeviation)}</span>
      <small>实持与目标的权重差绝对值加总后折半，含现金。</small>
    </div>}
    {reference && <div className="pr-line">
      <strong>全市场原版 · 历史记录</strong>
      <span>{cash(reference.capital)} 元 · 扣费 {signed(reference.net)}</span>
      <span>{reference.buys} 笔买入中有 {reference.blocked} 笔超出个人权限</span>
      {!!reference.blocked && <small>{Object.keys(reference.excluded).join('、')}</small>}
    </div>}
  </>;
}

function ResearchView({ data, busy, execute, select, track }: {
  track: (job: number) => void;
  data: Snapshot; busy: boolean; execute: Action; select: (id: number) => void;
}) {
  const [phase, setPhase] = useState<Phase>('holdout');
  const [parent, choose] = useState(data.available[0]?.id);
  const job = data.jobs.find(j => j.id === data.selected);
  const study = data.study;
  const sample = study?.[phase];
  const origin = job?.costParent;
  const comparison = data.jobs.find(j => j.kind === 'COST' && j.costParent === job?.id);
  const accounts = data.accounts.filter(a => a.job === job?.id && !a.members);
  const trial = accounts.find(a => a.costTrial && !a.control);
  const peer = accounts.find(a => a.costTrial && a.control);
  return <>
    <div className="pr-grid">
      <div className="pr-box">
        <h4>新建个人研究 · V{data.revision}</h4>
        <div className="pr-line">
          <select aria-label="全市场原策略" value={parent ?? ''} onChange={e => choose(Number(e.target.value))}>
            {!data.available.length && <option value="">暂无可适配的五分钟研究</option>}
            {data.available.map(s => <option key={s.id} value={s.id}>#{s.id} {s.name}</option>)}
          </select>
          <button type="button" className="pr-primary" disabled={busy || !parent}
            onClick={() => execute('ADAPT', {researchJob: parent})}>创建适配版</button>
        </div>
        <div className="pr-line">
          <button type="button" disabled={busy} onClick={() => execute('INDEPENDENT')}>验证低换手专项</button>
          <button type="button" disabled={busy} onClick={() => execute('ASTRA')}>Astra 自主研发</button>
        </div>
        <p>适配版沿用原研究的日期和源码，在权限内重新选股。专项研究取此前 50 个估值日，后 20 日留出。相同任务可直接打开。</p>
        <h4>个人档案 · 最近 40 项</h4>
        <div className="pr-jobs">
          {data.jobs.map(j => <button type="button" key={j.id} aria-pressed={data.selected === j.id}
            disabled={busy} onClick={() => select(j.id)}>
            <b>R{j.id}</b><span>{j.name ?? kinds[j.kind]}<small>{kinds[j.kind]}{j.parent && ' #' + j.parent} · V{j.revision} · 截至 {j.day}</small></span>
            <em>{state(j)}</em>
          </button>)}
          {!data.jobs.length && <p>从全市场研究创建个人适配版，或独立验证一个新假设。</p>}
        </div>
      </div>
      <div className="pr-box" aria-label="个人研究详情">
        {job && <div className="pr-line"><strong>R{job.id} · {job.name ?? kinds[job.kind]}</strong>
          <span>画像 V{job.revision} · {boards(job.profile)} · {cash(job.profile.capital)} 元 · 单股 ≤ {rate(job.profile.maxWeight)}</span>
          {study && <span>{study.paperTier === 'CORE' ? '核心模拟' : study.paperTier === 'EXPLORATORY' ? '探索模拟' : '仅历史'}</span>}
        </div>}
        {job && sample && study ? <>
          <div className="pr-line">
            <div className="dr-phase">{(['development', 'holdout'] as const).map(p =>
              <button key={p} type="button" aria-pressed={phase === p} onClick={() => setPhase(p)}>
                {p === 'development' ? '开发段' : '留出段'}</button>)}</div>
            <span>{sample.start} 至 {sample.end} · {sample.days} 日</span>
            <small>未复权首根五分钟 · 历史区间可能复用</small>
            {origin ? <button type="button" disabled={busy} onClick={() => select(origin)}>
              查看原策略 R{origin}</button> :
              comparison ? <button type="button" disabled={busy} onClick={() => select(comparison.id)}>
                查看成本对照 R{comparison.id}</button> :
              job.kind !== 'COST' && job.revision === data.revision && <button type="button" disabled={busy}
                className="pr-primary" onClick={() => execute('COST', {researchJob: job.id})}>验证小额调仓</button>}
          </div>
          {origin && job.revision === data.revision && <div className="pr-line pr-preview">
            <strong>独立前向模拟</strong>
            {trial && peer ? <>
              <span>实验 P{trial.id} · 原规则 P{peer.id} · {trial.costTrial?.firstDay} 起</span>
              <button type="button" onClick={() => track(job.id)}>查看前向对照</button>
            </> : <>
              <small>两边各用 {cash(job.profile.capital)} 元虚拟本金，从空仓开始，不加入统一组合。</small>
              <button type="button" className="pr-primary" disabled={busy || accounts.length > 0}
                onClick={() => execute('START_COST', {researchJob: job.id})}>开启配对模拟</button>
            </>}
          </div>}
          <Comparison key={job.id + phase} sample={sample} />
        </> : <p>{job?.message ?? '等待个人研究任务'}</p>}
        {job?.state === 'FAILED' && <div className="pr-line">
          <button type="button" disabled={busy} onClick={() => execute('RETRY', {researchJob: job.id})}>重试研究</button>
        </div>}
      </div>
    </div>
    {job && study && sample && <>
      {sample.costs && <PersonalCosts title={'R' + job.id + ' · ' + (phase === 'holdout' ? '留出段' : '开发段')}
        primary={{label: job.costParent ? '成本实验' : '个人主策略', costs: sample.costs.strategy}}
        peer={{label: job.costParent ? '原策略 R' + job.costParent : '同条件对照', costs: sample.costs.control}}
        names={data.stockNames} />}
      {sample.experiment && <CostDecisions key={job.id + phase} result={sample.experiment} names={data.stockNames} />}
      <div className="pr-box">
        {job.feedback && <FrozenBrief brief={job.feedback} />}
        <div className="pr-line"><strong>研究假设</strong>{study.hypothesis}</div>
        <div className="pr-line"><strong>主策略规则</strong>{study.adaptation}</div>
        <div className="pr-line"><strong>对照规则</strong>{study.controlDescription}</div>
        <div className="pr-line"><strong>证伪条件</strong>{study.falsifier}
          {study.tierReasons.length > 0 && <small>{study.tierReasons.join(' · ')}</small>}</div>
        {accounts.map(a => <div className="pr-line" key={a.id}>
          <strong>P{a.id} · {a.costTrial ? (a.control ? '原规则' : '成本实验') : (a.control ? '个人对照' : '个人主策略')}</strong>
          <span>权益 {cash(a.equity)} 元 · 已成交 {a.fills} 笔</span>
          <span>{a.crossPlan ? a.crossPlan.day + (a.crossPlan.consumed ? ' 已处理目标' : ' 开盘目标') : a.status}</span>
          {a.crossPlan && (Object.entries(a.crossTargets ?? {}).length ?
            Object.entries(a.crossTargets ?? {}).map(([code, weight]) =>
              <span key={code}>{data.stockNames[code]} {code} · {rate(weight)}</span>) : <span>无目标持仓</span>)}
        </div>)}
      </div>
      <TradeReview key={job.id} personal job={job.id} phase={phase} onPhase={setPhase}
        ledgerStamp={accounts.map(a => a.id + '-' + a.last + '-' + a.fills).join(',')} />
    </>}
  </>;
}

export function PersonalResearch() {
  const [page, show] = useState<typeof pages[number]>('研究对照');
  const [data, setData] = useState<Snapshot>();
  const [selected, select] = useState<number>();
  const [tracked, track] = useState<number>();
  const [refresh, reload] = useState(0);
  const [pending, setPending] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, fail] = useState('');
  const [notice, notify] = useState('');
  const busy = pending || loading;
  useEffect(() => {
    const controller = new AbortController();
    let timer: number | undefined;
    setLoading(true);
    api<Snapshot>(endpoint, {method: 'POST', signal: controller.signal,
      body: JSON.stringify({mode: 'personalResearch', version: 1, researchJob: selected}),
    }).then(result => {
      if (!controller.signal.aborted) {
        setData(result);
        fail('');
        if (result.jobs.some(j => !['DONE', 'FAILED'].includes(j.state))) {
          timer = window.setTimeout(() => reload(n => n + 1), 5000);
        }
      }
    }).catch((e: unknown) => {
      if (!controller.signal.aborted) {
        fail(e instanceof Error ? e.message : '个人研究读取失败');
      }
    }).finally(() => {
      if (!controller.signal.aborted) {
        setLoading(false);
      }
    });
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [selected, refresh]);

  const execute: Action = async (operation, arg = {}) => {
    if (!data || busy) {
      return;
    }
    setPending(true);
    fail('');
    notify('');
    try {
      const result = await api<{jobId?: number; revision?: number; id?: number}>(endpoint, {
        method: 'POST', body: JSON.stringify({mode: 'personalResearch', version: 1,
          researchJob: arg.researchJob, accountIds: arg.accountIds,
          personal: {operation, revision: data.revision, settings: arg.settings}}),
      });
      if (result.jobId) {
        select(result.jobId);
        if (operation === 'START_COST') {
          track(result.jobId);
          show('持续验证');
          notify('已开启 R' + result.jobId + ' 独立前向模拟');
        } else {
          show('研究对照');
          notify('已打开个人研究 R' + result.jobId);
        }
      } else {
        notify(result.revision ? '已保存画像 V' + result.revision : '已保存统一模拟组合 P' + result.id);
      }
      reload(n => n + 1);
    } catch (e) {
      fail(e instanceof Error ? e.message : '提交失败，请刷新后重试');
    } finally {
      setPending(false);
    }
  };
  return <section className="dr-desk pr-desk" aria-label="个人研究">
    <header className="pr-box pr-line">
      <strong>个人研究 · 仅模拟</strong>
      <div className="dr-phase">{pages.map(p => <button type="button" key={p} aria-pressed={p === page}
        onClick={() => { show(p); track(undefined); notify(''); }}>{p}</button>)}</div>
      {data && <span>V{data.revision} · {cash(data.profile.capital)} 元 · {boards(data.profile)} · 单股 ≤ {rate(data.profile.maxWeight)}</span>}
      <small>独立账本 · 全市场策略不变</small>
      <button type="button" disabled={busy} onClick={() => reload(n => n + 1)}>{loading ? '刷新中…' : '刷新'}</button>
    </header>
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {data && (page === '个人画像' ? <ProfileEditor key={data.revision} data={data} execute={execute} busy={busy} /> :
      page === '持续验证' ? <PersonalValidation key={data.revision} initialJob={tracked} data={data} busy={busy} execute={execute}
        open={job => {
          if (job) {
            select(job);
            show('研究对照');
          } else {
            show('统一组合');
          }
        }} /> :
      page === '统一组合' ? <PersonalPortfolio key={data.revision} data={data} execute={execute} busy={busy} /> :
        <ResearchView data={data} busy={busy} execute={execute} select={select}
          track={id => { track(id); show('持续验证'); notify(''); }} />)}
  </section>;
}
