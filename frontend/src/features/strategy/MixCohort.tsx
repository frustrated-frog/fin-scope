import { useState } from 'react';
import { delta, MixAnalysis, pct, rho, type MixDay, type MixSummary } from './MixAnalysis';
import { StudyUnavailable, useStudyReport } from './StudyRequest';
import './MixCohort.css';

type Member = { job: number; version: number; name?: string; end?: string; reason?: string };
type Pair = MixSummary & { jobs: [number, number] };
type Registration = { base: string; first: string; createdAt: string; target: number; pairs: number; deadline: string | null };
type Sample = {
  window: Period;
  base: string; end: string; days: number; members: Member[]; pairs: Pair[]; registration: Registration;
};
type Drill = {
  window: Period; members: Member[]; registration: Registration; selected: Pair & { rows: MixDay[] };
};
const periods = { registered: '登记后观察', prior: '登记前模拟' };
type Period = keyof typeof periods;
type Response = { window: Period } & (Sample | {
  reason: string; days?: number; registration?: Registration; members?: Member[];
});
const metrics = {
  overlap: '平均重叠', drawdown: '共同回撤', loss: '同跌', reduction: '回撤改善',
  rho: '收益相关', excess: '超额相关',
};
type Metric = keyof typeof metrics;
const explanations: Record<Metric, string> = {
  overlap: '双方均持仓时，逐股取较小的权益占比求和，再对这些收盘日取平均。未同时持仓显示空缺。',
  drawdown: '两账户同时低于各自区间前高的交易日数。颜色越深，同处回撤的时间越长。',
  loss: '两账户扣费日收益同时为负的交易日数。颜色越深，同跌天数越多。',
  reduction: '单位为百分点。两者中较小的最大回撤减去组合最大回撤，正值表示组合回撤小于两者。',
  rho: '按共同交易日的扣费日收益计算相关性。空缺表示样本不足或一方没有波动。',
  excess: '两账户分别减去当日沪深 300 涨跌幅后计算相关性。空缺表示样本不足或波动不可用。',
};

function reading(p: Pair, metric: Metric) {
  switch (metric) {
    case 'loss':
    case 'drawdown': {
      const n = metric === 'loss' ? p.risk.bothDown : p.risk.underwater;
      return { label: n + ' 日', strength: n / p.days, color: 'var(--st-warn)' };
    }
    case 'overlap': {
      const avg = p.risk.meanOverlap;
      return { label: pct(avg), strength: avg, color: 'var(--st-cyan)' };
    }
    case 'reduction':
      return { label: delta(p.reduction, '百分点'), strength: Math.min(1, Math.abs(p.reduction) * 10),
        color: p.reduction > 0 ? 'var(--st-up)' : 'var(--st-down)' };
    default: {
      const value = metric === 'rho' ? p.dependence.rho : p.dependence.excessRho;
      return { label: rho(value), strength: value == null ? null : Math.abs(value),
        color: value && value < 0 ? 'var(--st-indigo)' : 'var(--st-cyan)' };
    }
  }
}

function Members({ members }: { members: Member[] }) {
  return <div className="mx-table"><table aria-label="预登记账户结算进度">
    <thead><tr><th>登记研究</th><th>冻结主账户</th><th>最新核对收盘</th><th>登记核验</th></tr></thead>
    <tbody>{members.map(m => <tr key={m.job}>
      <th scope="row">#{m.job}　{m.name}</th><td>#{m.version}</td>
      <td>{m.end ?? '—'}</td><td>{m.reason ?? '基期已核平'}</td>
    </tr>)}</tbody>
  </table></div>;
}

function Detail({ pair, members, open }: { pair: Pair; members: Member[]; open: () => void }) {
  const [a, b] = pair.jobs;
  const { risk, dependence, combined } = pair;
  return <section className="mc-detail" aria-label="同批选中组合">
    <strong>#{a} × #{b}　共同 {pair.days} 日</strong>
    {pair.jobs.map(id => <div className="mc-name" key={id}>
      <b>#{id}</b> {members.find(m => m.job === id)?.name}
    </div>)}
    <table aria-label="选中组合扣费表现">
      <thead><tr><th>账户</th><th>净收益</th><th>最大回撤</th><th>成交笔数</th></tr></thead>
      <tbody>{([pair.left, pair.right, combined]).map((book, i) => <tr key={i}>
        <th scope="row">{i === 2 ? '组合' : '#' + pair.jobs[i]}</th><td>{delta(book.net)}</td>
        <td>{delta(-book.drawdown)}</td><td>{book.fills}</td>
      </tr>)}</tbody>
    </table>
    <dl>
      <dt>较沪深 300</dt><dd>{delta(combined.excess, '百分点')} 个百分点</dd>
      <dt>回撤改善</dt><dd>{delta(pair.reduction, '百分点')} 个百分点</dd>
      <dt>共同回撤 / 同跌</dt><dd>{risk.underwater} 日 / {risk.bothDown} 日</dd>
      <dt>平均重叠</dt><dd>{risk.invested ? pct(risk.meanOverlap) : '未同时持仓'}</dd>
      <dt>收益 / 超额相关</dt><dd>{rho(dependence.rho)} / {rho(dependence.excessRho)}</dd>
      <dt>税费 / 过窗未成</dt><dd>{combined.fees.toFixed(2)} 元 / {combined.expired} 笔</dd>
    </dl>
    {pair.samePath && <div className="mx-note">两账户权益、持仓和成交完全相同。</div>}
    {dependence.reason && <div className="mx-note">{dependence.reason}，暂不计算相关性。</div>}
    <button type="button" onClick={open}>查看共同区间逐日明细 →</button>
  </section>;
}

function sameSnapshot(sample: Sample, focus: Pair, drill: Drill) {
  const pair = drill.selected;
  return drill.window === sample.window && drill.registration.createdAt === sample.registration.createdAt &&
    drill.members.length === sample.members.length && drill.members.every((m, i) =>
      m.job === sample.members[i].job && m.version === sample.members[i].version) &&
    pair.jobs.join('/') === focus.jobs.join('/') && pair.base === sample.base && pair.end === sample.end &&
    pair.days === sample.days && pair.rows.length === sample.days &&
    pair.rows[pair.days - 1].day === sample.end &&
    pair.rows.every((row, i) => row.day > (i ? pair.rows[i - 1].day : sample.base)) &&
    pair.left.closing === focus.left.closing && pair.right.closing === focus.right.closing &&
    pair.risk.underwater === focus.risk.underwater && pair.risk.bothDown === focus.risk.bothDown &&
    pair.risk.meanOverlap === focus.risk.meanOverlap && pair.reduction === focus.reduction &&
    pair.dependence.rho === focus.dependence.rho && pair.dependence.excessRho === focus.dependence.excessRho;
}

function Ledger({ sample, focus, back }: { sample: Sample; focus: Pair; back: () => void }) {
  const [job, second] = focus.jobs;
  const { data, error, refresh } = useStudyReport<Drill | { reason: string }>(JSON.stringify({
    mode: 'alphaMixCohort', version: 1, cohortWindow: sample.window, researchJob: job, second,
  }));
  return <section className="mc-ledger" aria-label="全组共同区间逐日明细">
    <div className="mx-pair">
      <button type="button" onClick={back}>← 返回矩阵</button>
      <strong>{focus.jobs.map(id => '#' + id + ' ' + sample.members.find(m => m.job === id)?.name).join(' × ')}</strong>
      <span>全组共同 {sample.days} 日</span>
    </div>
    {!data ? <StudyUnavailable error={error} retry={refresh} /> : 'reason' in data ?
      <div className="mx-notice" role="status">{data.reason}</div> : !sameSnapshot(sample, focus, data) ?
        <div className="mx-notice" role="status">成员、结算日期或表现已变化，请刷新全组矩阵。</div> :
        <MixAnalysis job={job} second={second} data={data.selected} rows={data.selected.rows} />}
  </section>;
}

function Matrix({ sample, job }: { sample: Sample; job: number }) {
  const { members, pairs } = sample;
  const [metric, change] = useState<Metric>('drawdown');
  const [focus, select] = useState(() => pairs.find(p => p.jobs.includes(job)) ?? pairs[0]);
  const [showLedger, open] = useState(false);
  if (showLedger) {
    return <Ledger sample={sample} focus={focus} back={() => open(false)} />;
  }
  const byIds = new Map(pairs.map(p => [p.jobs.join('/'), p]));
  return <>
    <div className="mc-grid">
      <div>
        <div className="mc-controls">
          <div className="dr-phase" role="group" aria-label="全组比较指标">
            {(Object.keys(metrics) as Metric[]).map(k =>
              <button key={k} type="button" aria-pressed={k === metric} onClick={() => change(k)}>{metrics[k]}</button>)}
          </div>
          <span>点选交叉格查看组合</span>
        </div>
        <div className="mx-table">
          <table aria-label={'同批组合' + metrics[metric]} className="mc-matrix">
            <thead><tr><th>研究 / 主账户</th>{members.map(m =>
              <th key={m.job} scope="col" data-on={focus.jobs.includes(m.job)} title={m.name}>#{m.job}</th>)}</tr></thead>
            <tbody>{members.map(left => <tr key={left.job}>
              <th scope="row" data-on={focus.jobs.includes(left.job)} title={left.name}>
                <div className="mc-label"><b>#{left.job}<small>#{left.version}</small></b><span>{left.name}</span></div>
              </th>
              {members.map(right => {
                const a = left.job, b = right.job;
                if (a === b) {
                  return <td key={b} className="mc-self" aria-label="同一账户">·</td>;
                }
                const pair = byIds.get([Math.min(a, b), Math.max(a, b)].join('/'))!;
                const { label, strength, color } = reading(pair, metric);
                const shade = Math.round(100 * (.06 + .36 * (strength ?? 0)));
                const hint = strength != null ? '' : metric === 'overlap' ? '未同时持仓' : pair.dependence.reason ?? '无波动';
                return <td key={b}>
                  <button type="button" aria-pressed={focus === pair} onClick={() => select(pair)}
                    title={`#${a} × #${b}　${metrics[metric]} ${hint}`}
                    aria-label={`#${a} 对 #${b} ${metrics[metric]} ${hint}`}
                    style={{ backgroundColor: strength == null ? undefined : `color-mix(in srgb, ${color} ${shade}%, transparent)` }}>
                    {label}
                  </button>
                </td>;
              })}
            </tr>)}</tbody>
          </table>
        </div>
        <div className="mx-guide">{explanations[metric]} 矩阵对称，每组只统计一次。</div>
      </div>
      <Detail pair={focus} members={members} open={() => open(true)} />
    </div>
    <div className="mx-guide">各组按共同区间期初的实际资金合计，保留独立持仓、整手和税费。
      相关性可计算 {pairs.filter(p => p.dependence.rho != null).length} 组，未同时持仓 {pairs.filter(p => !p.risk.invested).length} 组。
      各组合复用账户，不能将组数当作独立样本数。</div>
  </>;
}

function valid(sample: Sample, period: Period) {
  const { members, pairs, registration } = sample;
  const entries = new Set(members.map(m => m.job));
  const dates = period === 'prior' ? sample.end === registration.base :
    sample.base === registration.base && sample.end >= registration.first && sample.days <= registration.target;
  return dates && members.length >= 2 && entries.size === members.length && sample.days > 0 &&
    pairs.length === registration.pairs && pairs.length === entries.size * (entries.size - 1) / 2 &&
    new Set(pairs.map(p => p.jobs.join('/'))).size === pairs.length &&
    pairs.every(p => p.days === sample.days && p.base === sample.base && p.end === sample.end &&
      p.jobs[0] < p.jobs[1] && p.jobs.every(id => entries.has(id)));
}

export function MixCohort({ job, settled }: { job: number; settled?: string }) {
  const [period, change] = useState<Period>('registered');
  const { data, error, refresh, key } = useStudyReport<Response>(
    JSON.stringify({ mode: 'alphaMixCohort', version: 1, cohortWindow: period }), settled);
  const invalid = data && (data.window !== period || (!('reason' in data) && !valid(data, period)));
  const reg = data?.registration;
  return <section className="dr-mix mc-panel" aria-label="预登记组合全组复核">
    <header>
      <div className="dr-phase" role="group" aria-label="全组结算区间">
        {(Object.keys(periods) as Period[]).map(k =>
          <button key={k} type="button" aria-pressed={period === k} onClick={() => change(k)}>{periods[k]}</button>)}
      </div>
      <strong>冻结模拟 · 沪深 300</strong>
      {data && !invalid && <span>{'reason' in data ? '仅计全员共同结算日' :
        `${data.base} 至 ${data.end} 收盘 · ${data.days} 个共同收益日`}</span>}
      <button type="button" disabled={!data && !error} onClick={refresh}>刷新</button>
    </header>
    {invalid || !data ? <StudyUnavailable retry={refresh} error={invalid ? '登记成员、组合数量或全组结算区间不一致' : error} /> : <>
      {reg && <div className="mc-meta">
        <strong>{data.members && `${data.members.length} 个账户　`}{reg.pairs} 组</strong>
        <span>登记于 {reg.createdAt.slice(0, 16).replace('T', ' ')}　基期 {reg.base} 收盘</span>
        {period === 'registered'
          ? <span>从 {reg.first} 起　{data.days ?? '待核'} / {reg.target} 日　{reg.deadline ? '截至 ' + reg.deadline : '结束日待日历确认'}</span>
          : <span>仅展示登记前的共同模拟，未计入登记后观察</span>}
      </div>}
      {data.members && !data.members.some(m => m.job === job) && <div className="mx-note">
        研究 #{job} 未参与本期登记，以下为原登记成员。
      </div>}
      {'reason' in data ? <>
        <div className="mx-notice" role="status">{data.reason}</div>
        {data.members && <Members members={data.members} />}
      </> : <Matrix key={key} sample={data} job={job} />}
    </>}
  </section>;
}
