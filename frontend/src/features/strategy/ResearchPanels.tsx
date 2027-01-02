import { useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import type { Daily, ExistingStudy, PythonResearch, Row } from './AlphaResearch';
import type { CrossCampaign } from './CrossSectionResearch';
import './ResearchPanels.css';

const amount = (value: number) => value.toLocaleString('zh-CN', { maximumFractionDigits: 2 });
const percent = new Intl.NumberFormat('zh-CN', {
  style: 'percent', signDisplay: 'exceptZero', minimumFractionDigits: 2, maximumFractionDigits: 2,
});

function ReturnValue({ value }: { value: number | null }) {
  if (value == null) {
    return <span>缺估值</span>;
  }
  return <b className={value > 0 ? 'positive' : value < 0 ? 'negative' : undefined}>{percent.format(value)}</b>;
}

function replayType(study: ExistingStudy) {
  if (study.arms.length) {
    return '版本对照';
  }
  if (study.morningExits) {
    return '退出规则';
  }
  return study.revisions ? '行情修订' : '成交归因';
}

function replayRange(start?: string, end?: string) {
  if (!start) {
    return '未提供区间';
  }
  return end && start !== end ? start + ' — ' + end : start;
}

function ReplayComparison({ study }: { study: ExistingStudy }) {
  const [cashStart, setCashStart] = useState(false);
  const phase = study.morningExits?.['检验'];
  const quotes = !study.arms.length && !phase ? study.revisions : undefined;
  const inherited = !cashStart && quotes?.accountReplay?.arms ? quotes.accountReplay : undefined;
  const rows = study.arms.length ? study.arms
    : Object.entries(phase?.results ?? inherited?.arms ?? quotes?.arms ?? {}).map(([label, values]) => ({ label, ...values }));
  const extent = Math.max(...rows.map(row => Math.abs(row.net ?? 0)), 0);
  const benchmark = study.arms[0]?.benchmark;
  const commonBenchmark = benchmark != null && study.arms.every(row => row.benchmark === benchmark);
  return <section className="rp-comparison" aria-label="复验收益对照">
    <div className="rp-heading">
      <strong>{study.title}</strong>
      <time>{phase ? '检验段 ' + replayRange(phase.start, phase.end) : replayRange(study.start, study.end)}</time>
    </div>
    {quotes?.accountReplay?.arms && <div className="rp-tabs" role="group" aria-label="行情修订回放起点">
      <button aria-pressed={!cashStart} onClick={() => setCashStart(false)}>继承账户持仓</button>
      <button aria-pressed={cashStart} onClick={() => setCashStart(true)}>现金起步</button>
    </div>}
    <div className="rp-axis">
      <span>回放方案</span><span>0%</span><span>扣费收益</span><span>费用 / 元</span><span>成交 / 笔</span>
    </div>
    {rows.map(row => {
      const width = extent && row.net != null ? Math.abs(row.net) / extent * 50 : 0;
      return <div className="rp-bar-row" key={row.label}>
        <strong>{row.label}</strong>
        <div className="rp-track" aria-hidden="true">
          {row.net != null && <i style={{ width: width + '%', left: (row.net < 0 ? 50 - width : 50) + '%' }}
            className={row.net < 0 ? 'negative' : 'positive'} />}
        </div>
        <ReturnValue value={row.net} /><span>{row.fees.toFixed(2)}</span><span>{row.fills}</span>
      </div>;
    })}
    {!rows.length && <p>该研究暂无可比较的方案。</p>}
    <div className="rp-caption">
      {phase ? <>原版成交 {study.fills ?? '—'} 笔 · 全期扣费收益 <ReturnValue value={study.net ?? null} /></>
        : inherited ? <>期初权益 {inherited.initialEquity == null ? '未归档' : '¥' + amount(inherited.initialEquity)}
          {' · '}{inherited.status} · 买入指令变化 {inherited.changedBuys ?? '—'} 次</>
        : quotes ? <>现金起步 ¥{amount(quotes.capital)} · {quotes.points} 个决策时点 · 买入指令变化 {quotes.changedBuys} 次</>
        : commonBenchmark && <>{study.benchmarkLabel ?? '同期基准'} <ReturnValue value={benchmark} /></>}
      {study.arms.length > 0 && study.revisions && <span>最近决策 {study.revisions.start.slice(0, 10)}</span>}
    </div>
  </section>;
}

export function ReplayDesk({ studies, children }: {
  studies: ExistingStudy[];
  children: (study: ExistingStudy) => ReactNode;
}) {
  const [key, select] = useState('');
  const [expanded, expand] = useState(false);
  const selected = studies.find(study => study.key === key) ?? studies[0];
  if (!selected) {
    return null;
  }
  return <article className="rw-panel rp-desk" aria-label="既有策略复验">
    <header><h4>既有策略复验</h4><span>{studies.length} 项研究 · 历史回放与前向模拟</span>
      <button className="rp-action" aria-expanded={expanded} onClick={() => expand(!expanded)}>
        {expanded ? '收起复验明细 ↑' : '查看复验明细 ↓'}
      </button>
    </header>
    <div className="rp-split">
      <div className="rp-list" role="group" aria-label="复验策略">
        <div className="rp-item"><span>策略名称</span><span>复验类型</span><span>回放截止</span></div>
        {studies.map(study => <button key={study.key} className="rp-item" aria-pressed={study === selected}
          onClick={() => select(study.key)}>
          <strong title={study.title}>{study.title}</strong>
          <span>{replayType(study)}</span><time>{study.end ?? study.revisions?.start.slice(0, 10) ?? '—'}</time>
        </button>)}
      </div>
      <ReplayComparison key={selected.key} study={selected} />
    </div>
    {expanded && <section className="rp-full" key={selected.key} aria-label="复验明细">
      <div className="rp-heading"><strong>{selected.title} · 复验明细</strong>
        {selected.horizons && <time>检验段 {replayRange(selected.horizons.start, selected.horizons.end)}</time>}
      </div>
      {children(selected)}
    </section>}
  </article>;
}

function ReadingPane({ sections }: { sections: [string, string | undefined][] }) {
  const [tab, change] = useState('');
  const [expanded, expand] = useState(false);
  const [clipped, clip] = useState(false);
  const body = useRef<HTMLParagraphElement>(null);
  const filled = sections.filter(([, text]) => text);
  const current = filled.find(([name]) => name === tab) ?? filled[0];
  useLayoutEffect(() => {
    const area = body.current;
    if (!area || expanded) {
      return;
    }
    const check = () => clip(area.scrollHeight > area.clientHeight + 1);
    check();
    if (typeof ResizeObserver !== 'undefined') {
      const observer = new ResizeObserver(check);
      observer.observe(area);
      return () => observer.disconnect();
    }
  }, [current?.[1], expanded]);
  if (!current) {
    return null;
  }
  return <div className="rp-reader">
    <div className="rp-tabs">
      {filled.map(([name]) => <button key={name} aria-pressed={name === current[0]} onClick={() => {
        change(name);
        expand(false);
      }}>
        {name}
      </button>)}
      {clipped && <button className="rp-more" aria-expanded={expanded} onClick={() => expand(!expanded)}>
        {expanded ? '收起全文 ↑' : '展开全文 ↓'}
      </button>}
    </div>
    <div className="rp-text" role="region" aria-label={current[0]}>
      <p ref={body} className={expanded ? undefined : 'rp-clamp'}>{expanded
        ? current[1]?.replace(/(.{65,}?[。！？])(?=.)/g, '$1\n') : current[1]}</p>
    </div>
  </div>;
}

function ResearchStages({ study }: { study: CrossCampaign['studies'][number] }) {
  const execution = study.dailyExecution ?? study.execution;
  if (!execution?.development && !execution?.holdout) {
    return null;
  }
  return <div className="rp-stages" aria-label="历史整手回放">
    {(['development', 'holdout'] as const).map(key => {
      const sample = execution[key];
      const dates = sample?.start && sample.end ? sample : study[key];
      return <div key={key}>
        <div>{key === 'development' ? '开发段' : '留出段'} · {study.dailyExecution ? '日线近似' : '五分钟撮合'}
          {dates?.start && dates.end && <time>{dates.start.slice(5)} — {dates.end.slice(5)}</time>}
        </div>
        {sample ? <div>扣费 <ReturnValue value={sample.strategy.net} />对照 <ReturnValue value={sample.control.net} /></div>
          : <span>暂无整手回放</span>}
      </div>;
    })}
  </div>;
}

function researchStatus(job: PythonResearch) {
  if (job.state === 'FAILED') {
    return '执行失败';
  }
  if (job.state === 'CONCLUDED') {
    return '已结题';
  }
  if (job.state === 'WAITING_DATA') {
    return '等待数据';
  }
  if (job.versions.some(item => item.started)) {
    return '前向研究';
  }
  return job.state === 'DONE' ? '历史研究' : '进行中';
}

function researchName(job: PythonResearch, match?: CrossCampaign) {
  const names = match?.studies.map(item => item.name).filter(Boolean);
  if (names?.length) {
    return names.join('、');
  }
  return job.versions[0]?.name || job.direction?.hypothesis?.split(/[。！？\n]/)[0] || job.source?.title || '正在形成研究假设';
}

export function AstraDesk({ jobs, campaigns, children }: {
  jobs: PythonResearch[];
  campaigns: CrossCampaign[];
  children: (job: PythonResearch) => ReactNode;
}) {
  const [selected, select] = useState<number>();
  const [filter, narrow] = useState('');
  const [query, search] = useState('');
  const groups = [...new Set(jobs.map(job => job.direction?.mechanism).filter((name): name is string => !!name))];
  const entries = jobs.map(job => {
    const campaign = job.dynamicUniverse ? campaigns.find(batch => batch.id === job.id) : undefined;
    return { job, name: researchName(job, campaign), plan: campaign?.discoveryPlan,
      study: campaign?.studies.length === 1 ? campaign.studies[0] : undefined };
  }).filter(({ job, name }) => (!filter || job.direction?.mechanism === filter)
    && [name, '#' + job.id, job.day, job.createdDay, job.direction?.hypothesis, job.source?.title]
      .join(' ').toLowerCase().includes(query.trim().toLowerCase()));
  const current = entries.find(entry => entry.job.id === selected) ?? entries[0];
  const job = current?.job;
  const stability = current?.study?.stability;
  const direction = job?.direction;
  const related = job && jobs.find(item => job.replayOf
    ? item.id === job.replayOf
    : item.replayOf === job.id && item.state === 'DONE');
  return <article className="rw-panel rp-desk rp-astra" aria-label="Astra 完整策略研究">
    <header>
      <h4>Astra 完整策略研究</h4>
      <div className="rp-filters" role="group" aria-label="研究机制">
        <button aria-pressed={!filter} onClick={() => narrow('')}>全部 <b>{jobs.length}</b></button>
        {groups.map(group => <button key={group} aria-pressed={filter === group} onClick={() => narrow(group)}>
          {group}
        </button>)}
      </div>
      <input type="search" aria-label="搜索 Astra 研究" placeholder="搜索编号、策略或研究假设" value={query}
        onChange={event => search(event.target.value)} />
    </header>
    {!job ? <p role="status">{jobs.length ? <>没有匹配的研究。<button onClick={() => {
      narrow('');
      search('');
    }}>清除筛选</button></> : '等待首个完整 Python 研究任务。'}</p> : <>
      <div className={'rp-split' + (entries.length < 5 ? ' rp-short' : '')}>
        <div className="rp-list" role="group" aria-label="Astra 研究目录">
          <div className="rp-item"><span>编号</span><span>研究日</span><span>研究主题</span><span>机制</span><span>状态</span></div>
          {entries.map(({ job: item, name }) => <button className="rp-item" key={item.id}
            aria-pressed={item === job} onClick={() => select(item.id)}>
            <span>#{item.id}</span><time dateTime={item.createdDay ?? item.day}>{(item.createdDay ?? item.day).slice(5)}</time>
            <strong title={name}>{name}</strong><span>{item.direction?.mechanism || '待生成'}</span>
            <span data-state={researchStatus(item)}>{researchStatus(item)}</span>
          </button>)}
        </div>
        <section className="rp-dossier" aria-label="选中研究" key={job.id}>
          <div className="rp-heading"><strong><em>#{job.id}</em> {current.name}</strong><time>{job.createdDay ?? job.day}</time></div>
          <div className="rp-byline">
            {job.replayOf && <b>复验 #{job.replayOf} · 仅历史</b>}
            {related && <button className="rp-action" onClick={() => {
              if (!entries.some(item => item.job === related)) {
                search('');
                narrow('');
              }
              select(related.id);
            }}>{job.replayOf ? '查看原任务' : '查看已完成的历史复验'} #{related.id}</button>}
            {job.createdDay && job.createdDay !== job.day && <span>回测截至 {job.day}</span>}
            {direction?.mechanism && <b>{direction.mechanism}</b>}
            {job.directionCheck && <span>{job.directionCheck.attempts === 1
              ? '选题首次校验通过'
              : '选题纠正后通过 · ' + job.directionCheck.corrections.join('、')
                .replace('sourceId', '来源编号').replace('pool', '股票池').replace('baseVersion', '父版本')
                .replace('mechanism', '机制')}</span>}
            {job.funding && <span>虚拟本金 <b>¥{amount(job.funding.amount)}</b></span>}
            {!!direction?.baseVersion && <span>从 #{direction.baseVersion} 独立迭代</span>}
            {job.source?.title && <span>来源 {job.source.url
              ? <a href={job.source.url} target="_blank" rel="noreferrer">{job.source.title} ↗</a> : job.source.title}</span>}
          </div>
          {current.plan?.executionIssue ? <div className="rp-byline">执行偏差 · {current.plan.executionIssue}</div>
            : current.study && <ResearchStages study={current.study} />}
          <ReadingPane sections={current.plan ? [
            ['研究假设', current.study?.hypothesis || current.plan.source.idea],
            ['证伪条件', current.plan.falsifier],
            ['对照方案', current.study?.controlDescription || current.plan.source.contrast],
            ['选题依据', current.plan.source.detail],
          ] : [
            ['研究假设', direction?.hypothesis], ['证伪条件', direction?.falsifier],
            ['对照方案', direction?.comparison], ['本金依据', job.funding?.reason],
          ]} />
          {stability && <div className="rp-byline" aria-label="历史分段验收">
            <b>留出 {stability.days ?? '—'} 日 · {stability.eligible ? '分段通过' : '分段未通过'}</b>
            {stability.blocks.length > 0 && <span title="每段 20 个交易日，扣费后盈利并同时超过对照与沪深300">
              达标 {stability.wins}/{stability.blocks.length} 段</span>}
            <span>{stability.reasons.join('，')}</span>
          </div>}
          <div className="rp-outcome">
            <div>{related && job.state === 'FAILED' && '原任务失败记录 · '}{job.message}
              {job.enrollment && job.enrollment !== job.message && <small>{job.enrollment}</small>}</div>
            {job.dynamicUniverse && <a className="rp-action" href={'#cross-research-' + job.id}>查看逐日股票池和回测对照 ↑</a>}
          </div>
        </section>
      </div>
      {(!!job.pair.length || !!job.forward?.length) && <div className="rp-results">{children(job)}</div>}
    </>}
  </article>;
}

function Formula({ text }: { text: string }) {
  return <code>{text.split(/(\b(?:if|else|and|or|not)\b|\b\d+(?:\.\d+)?\b)/g).map((token, i) =>
    i % 2 ? <span data-break={token === 'if' || undefined} className={/^\d/.test(token) ? 'rp-number' : 'rp-keyword'} key={i}>{token}</span> : token)}</code>;
}

export function ProposalDesk({ daily, row, sample, children }: {
  daily?: Daily;
  row: Pick<Row, 'capital' | 'stale'>;
  sample: string;
  children?: ReactNode;
}) {
  const spec = daily?.spec;
  const actualOpen = daily?.executionMethod === 'RAW_FIRST_5M';
  return <article className="rw-panel rp-desk rp-proposal" aria-label={spec ? 'Codex 提案' : '策略规则'}>
    <header>
      <h4>{spec ? 'Codex 提案' : '策略规则'}</h4>
      {spec && <><time>{daily.date}</time><strong>{spec.title}</strong>{spec.source && <b>{spec.source}</b>}</>}
      <span>{sample === '前向模拟' ? sample : sample + '期回测'} · ¥{amount(row.capital)} · {row.stale} 个持仓日沿用旧估值</span>
    </header>
    {spec ? <div className="rp-split">
      <ReadingPane key={daily.date} sections={[
        ['策略逻辑', spec.rationale], ['可检验预测', spec.prediction], ['失效条件', spec.falsifier], ['对照方案', spec.comparison],
      ]} />
      <section className="rp-rules" aria-label="提案参数">
        <dl>
          <div><dt>计划持有</dt><dd>{spec.days} <span>交易日</span></dd></div>
          <div><dt>收盘止损</dt><dd>−{spec.stop}%</dd></div>
          <div><dt>持股上限</dt><dd>3 <span>只</span></dd></div>
          <div><dt>单股预算</dt><dd>1/3 <span>权益</span></dd></div>
        </dl>
        <div className="rp-heading"><strong>选股评分公式</strong><span>{actualOpen ? '首根 5 分钟 · 未复权' : '复权开盘近似'}</span></div>
        {spec.formula ? <Formula text={spec.formula} /> : <p>本期未归档公式。</p>}
      </section>
    </div> : children}
    <details className="rp-method">
      <summary>选股范围、交易成本与入选规则</summary>
      <dl>
        <div><dt>股票池</dt><dd>沪深历史行业成分，连续 21 日行情，前 20 日平均成交额至少 2,000 万元，行业至少 5 只。</dd></div>
        <div><dt>建仓约束</dt><dd>最多 3 只，每行业 1 只，每只预算为权益的 1/3。T+1，按整手交易。</dd></div>
        <div><dt>费用与撮合</dt><dd>单边佣金 0.03%，最低 5 元，卖出印花税 0.05%，计入滑点。
          {actualOpen ? '按首根五分钟实际未复权行情撮合。' : '存档日线用复权开盘近似成交，存档财报策略的分钟量按金额估算。'}</dd></div>
        <div><dt>估值与基准</dt><dd>期末持仓按收盘估值，未强制卖出。指数自区间前收起算。</dd></div>
        <div><dt>入选规则</dt><dd>两档检验均需盈利、跑赢指数和被动对照、回撤不超 10%、估值完整、至少 3 个入场日和 5 次完整交易。
          补涨另需跑赢领涨和行业抽样。重复使用的历史区间只用于筛选。</dd></div>
        <div><dt>模拟执行</dt><dd>每日新提案通过后，从后续交易日开始独立记账，最多两套，各 1 万元。
          盘前冻结委托，09:35 至 09:40 前按首根 5 分钟线开盘价加滑点撮合，日终估值。
          模拟账户回撤达 10% 后停止买入并尝试退出。休眠漏跑不补单。已开户提案可在「模拟执行 → 账户运行」查看。</dd></div>
      </dl>
    </details>
  </article>;
}
