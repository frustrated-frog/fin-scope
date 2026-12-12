import { useState } from 'react';
import { percent } from './OvernightHorizons';
import { ShadowAccounts } from './OvernightShadowAccounts';
import type { LossComparison, LossDay, LossGroup, LossMethod, LossStudy, ShadowSummary } from './overnightShadowTypes';
import type { OvernightAutomationJob } from './overnightTypes';
import './OvernightLossGuard.css';

const methods = { direction: '原方向榜', score: '风险调整全排序', distributionSwap: '分布概率换股', directSwap: '分类概率换股' };
const arms = Object.keys(methods) as LossMethod[];
const names: Record<string, string> = {
  MOMENTUM: '量价强势', PRICE_STRENGTH: '价格强度', BROAD_RESEARCH: '分散观察', UNKNOWN: '来源未记录',
  ABOVE: '高于历史基准', OTHER: '不高于历史基准',
};
const rate = (n?: number | null) => n == null ? '—' : `${(100 * n).toFixed(1)}%`;
function gap(n: number | null) {
  if (n == null) {
    return '样本不足';
  }
  const rounded = (100 * n).toFixed(3);
  return Number(rounded) === 0 ? '0.000' : `${n > 0 ? '+' : ''}${rounded}`;
}
const rule = '按亏损概率换股时，原方向前三最多替换一只。风险最高者须同时高于历史基准和当日第 75 分位，按原榜顺序换入首只低于基准和中位数的候选。';
const difference = (d: LossDay, method: LossMethod) => d.net[method] - d.net.direction;

export function LossRanking({ study, job, onSelect }: {
  study: LossStudy; job: OvernightAutomationJob; onSelect: (code: string) => void;
}) {
  if (study.status !== 'READY') {
    return <p>{study.status === 'ONE_CLASS' ? '历史样本只有一类，无法估计亏损概率。'
      : `有效训练 ${study.days} 日，至少需要 ${study.minimumDays} 日。`}</p>;
  }
  const lists = study.lists;
  const rows = [...study.rows].sort((a, b) => (b.direction ?? -1) - (a.direction ?? -1) || a.code.localeCompare(b.code));
  return <>
    <p>次日 10:00 扣费亏损 ≥ 2% · 同期历史基准 {rate(study.prior)} · 训练 {study.days} 日 / {study.samples} 条
      · 结算截至 {study.through?.replace('T', ' ').slice(0, 16)}</p>
    <table aria-label="冻结亏损概率"><thead><tr><th>原方向榜 / 股票</th><th>候选来源</th>
      <th>分布概率</th><th>分类概率</th><th>风险调整全排序</th><th>分布单换</th><th>分类单换</th></tr></thead>
      <tbody>{rows.map((r, i) => <tr key={r.reportId}>
        <th><button type="button" onClick={() => onSelect(r.code)}>{r.direction == null ? '无排名' : i + 1}{'　'}
          {job.candidates?.find(c => c.instrumentCode === r.code)?.instrumentName ?? r.code}</button><small>{r.code}</small></th>
        <td>{names[r.lane ?? 'UNKNOWN'] ?? r.lane}</td><td>{rate(r.loss)}</td><td>{rate(r.direct)}</td>
        {arms.slice(1).map(method => {
          const held = lists?.direction.includes(r.code);
          const chosen = lists?.[method].includes(r.code);
          return <td key={method}>{chosen ? held ? '保留' : '换入' : held ? '换出' : '—'}</td>;
        })}
      </tr>)}</tbody></table>
    <p>{lists ? rule : '可比较的方向评分不足三只，未形成替换名单。'} 仅有历史方向比例的股票不参与排名。</p>
  </>;
}

function Buckets({ group }: { group: LossGroup }) {
  return <>
    <table aria-label="预警和候选来源核验"><thead><tr><th>按记录统计</th><th>核验 / 预测</th>
      <th>分类概率</th><th>分布概率</th><th>实际亏损 ≥ 2%</th><th>亏损 ≥ 5% / 条</th><th>盈利 / 条</th><th>平均净收益</th></tr></thead>
      <tbody>{group.buckets.map(b => <tr key={b.kind + b.name}><th>{b.kind === 'risk' ? '分类 · ' : '来源 · '}{names[b.name] ?? b.name}</th>
        <td>{b.count} / {b.total}</td><td>{rate(b.direct)}</td><td>{rate(b.loss)}</td>
        <td>{b.losses == null ? '待核验' : `${b.losses} 条 · ${rate(b.losses / b.count)}`}</td>
        <td>{b.severe ?? '—'}</td><td>{b.positive ?? '—'}</td><td data-change={Math.sign(b.net ?? 0)}>{percent(b.net)}</td>
      </tr>)}</tbody></table>
    <p>以每次预测当时的历史亏损率分组。表中按有结算价的记录等权，顶部误差按交易日等权。
      {group.comparison && '预警和来源分别统计同一批候选，包含不参与方向排名的股票。'}</p>
    {group.sourcePairs && (group.sourcePairs.length ? <>
      <table aria-label="候选来源同日配对"><thead><tr><th>同日来源对照</th><th>完整 / 共现日</th>
        <th>本组 / 对照净收益</th><th>差额 / 百分点</th><th>领先日</th><th>去最佳日差额 / 百分点</th><th>亏损 ≥ 5% 占比差 / 百分点</th></tr></thead>
        <tbody>{group.sourcePairs.map(pair => {
          const diff = pair.net != null && pair.base != null ? pair.net - pair.base : null;
          return <tr key={pair.name}><th>{names[pair.name]} 对 {names[pair.baseline]}</th><td>{pair.paired} / {pair.windows} 日</td>
            {diff == null ? <td colSpan={5}>两组均完整结算的日期不足</td> : <>
              <td>{percent(pair.net)} / {percent(pair.base)}</td><td data-change={Math.sign(diff)}>{gap(diff)}</td>
              <td>{pair.wins} / {pair.paired} 日</td><td>{gap(pair.withoutBest ?? null)}</td>
              <td>{gap(pair.severeGap ?? null)}</td>
            </>}</tr>;
        })}</tbody></table>
      <p>只比较两组同时出现且组内预测全部结算的日期，逐日等权。差额为本组减分散观察组，亏损占比差为正表示本组风险更高。少数日期的差异仅供观察。</p>
    </> : <p>尚无两类候选同时出现的交易日。</p>)}
    {group.latest && <><p>最近持仓 · {group.end} · 相对当日收盘价扣除卖出成本</p>
      <table aria-label="持仓亏损预警核验"><thead><tr><th>证券代码</th><th>历史基准</th><th>分布概率</th><th>分类概率</th><th>实际净收益</th></tr></thead>
        <tbody>{group.latest.map(r => <tr key={r.reportId}><th>{r.code}</th><td>{rate(r.prior)}</td>
          <td>{rate(r.loss)}</td><td>{rate(r.direct)}</td><td data-change={Math.sign(r.actual ?? 0)}>
            {r.actual == null ? '待核验' : percent(r.actual)}</td></tr>)}</tbody></table></>}
  </>;
}

function DailyChanges({ days, method }: { days: LossDay[]; method: LossMethod }) {
  const [date, setDate] = useState('');
  const delta = (d: LossDay) => difference(d, method);
  const worst = days.reduce((a, b) => delta(b) < delta(a) ? b : a);
  const day = days.find(d => d.day === date) ?? worst;
  const scale = Math.max(.0001, ...days.map(d => Math.abs(delta(d))));
  const original = day.lists.direction;
  const current = day.lists[method];
  const changes = [...new Set([...original, ...current])];
  return <>
    <div className="on-blend-stats"><span><b>{methods[method]} · 较原榜差额 / 百分点</b></span>
      <span>点选日期查看换股 · 最大落后日 {delta(worst) < 0 ? worst.day : '无'}</span></div>
    <div className="on-loss-days" role="group" aria-label="选择换股日">
      {days.map(d => <button type="button" key={d.day} aria-pressed={day.day === d.day}
        aria-label={`${d.day} 差额 ${gap(delta(d))} 个百分点`} onClick={() => setDate(d.day)}>
        <span data-change={Math.sign(delta(d))}>{gap(delta(d))}</span>
        <i aria-hidden="true" data-change={Math.sign(delta(d))}><b style={{ height: Math.abs(delta(d)) / scale * 50 + '%' }} /></i>
        <span>{d.day.slice(5).replace('-', '/')}</span>
      </button>)}
    </div>
    <div className="on-loss-date"><b>{day.day}</b> 原方向前三 {percent(day.net.direction)}　{methods[method]} {percent(day.net[method])}
      <strong data-change={Math.sign(delta(day))}>{gap(delta(day))} 个百分点</strong></div>
    <table aria-label="当日换股得失"><thead><tr><th>调整</th><th>证券代码</th><th>候选来源</th><th>上涨概率</th>
      <th>分布亏损概率</th><th>分类亏损概率</th><th>实际净收益</th></tr></thead>
      <tbody>{changes.map(code => {
        const r = day.rows[code];
        const label = !original.includes(code) ? '换入' : current.includes(code) ? '保留' : '换出';
        return <tr key={code}><th>{label}</th><td>{code}</td><td>{names[r.lane ?? 'UNKNOWN'] ?? r.lane}</td><td>{rate(r.direction)}</td>
          <td>{rate(r.loss)}</td><td>{rate(r.direct)}</td><td data-change={Math.sign(r.actual ?? 0)}>{percent(r.actual)}</td></tr>;
      })}</tbody></table>
  </>;
}

function Changes({ data, cohort }: { data: LossComparison; cohort: string }) {
  const [method, setMethod] = useState<LossMethod>('score');
  const results = data.arms;
  if (!results || !data.daily.length) {
    return <p>可比较窗口 {data.windows} 日，暂没有四份名单都完整结算的交易日。缺价不补位。</p>;
  }
  const active = results[method];
  return <>
    <p>前三 · 四榜完整配对 {data.paired} / {data.windows} 日，缺价不补位。按决策后 5 分钟的开盘价估算入场。选择排序方法查看逐日差额。</p>
    <table aria-label="亏损预警换股对照"><thead><tr><th>选择实验</th><th>日均净收益</th><th>较原榜 / 百分点</th>
      <th>盈利 / 条</th><th>亏损 ≥ 2% / 条</th><th>亏损 ≥ 5% / 条</th><th>领先 / 换股日</th><th>剔除最佳 / 最差日后 · 百分点</th></tr></thead>
      <tbody>{arms.map(key => {
        const a = results[key];
        const diff = a.net - results.direction.net;
        return <tr key={key} className={key === method ? 'on-loss-selected' : undefined}>
          <th>{key === 'direction' ? methods[key] : <button type="button" aria-pressed={key === method}
            onClick={() => setMethod(key)}>{methods[key]}</button>}</th>
          <td data-change={Math.sign(a.net)}>{percent(a.net)}</td>
          <td data-change={Math.sign(diff)}>{key === 'direction' ? '基准' : gap(diff)}</td>
          <td>{a.positive}</td><td>{a.losses}</td><td>{a.severe}</td>
          <td>{key === 'direction' ? '—' : `${a.wins} / ${a.changed} 日`}</td>
          <td>{key === 'direction' ? '—' : a.withoutBest == null ? '样本不足' : `${gap(a.withoutBest)} / ${gap(a.withoutWorst)}`}</td>
        </tr>;
      })}</tbody></table>
    <div className="on-blend-stats"><span>{methods[method]} · 替换 <b>{active.replaced} 次</b></span>
      <span>换出 / 换入亏损 ≥ 2% 的股票 <b>{active.removedLoss} / {active.addedLoss} 条</b></span>
      <span>换出 / 换入盈利股 <b>{active.removedUp} / {active.addedUp} 条</b></span></div>
    <DailyChanges key={cohort + method} days={data.daily} method={method} />
    <details className="on-continuation-audit"><summary>核验口径与换股规则</summary>
      <p>{rule} 两种概率分别来自净收益分布和直接分类模型。全排序按风险调整分重新选前三。
        去最佳和最差日差额分别剔除相对原榜差额最大和最小的一日，单位为百分点。上涨概率指次日收盘相对决策价。</p>
    </details>
  </>;
}

const tabs = ['换股得失', '候选来源', '整手模拟'] as const;

export function LossPerformance({ study, cutoff }: { study: ShadowSummary; cutoff: string }) {
  const [cost, setCost] = useState<number>();
  const [tab, setTab] = useState<typeof tabs[number]>('换股得失');
  const groups = study.lossGuard?.groups.filter(g => g.cutoff === cutoff) ?? [];
  const group = groups.find(g => g.costBps === cost) ?? groups[0];
  const tail = cutoff !== '15:00';
  return <>
    {study.lossGuardError && <p role="alert">部分亏损预警无法核验，统计可能不完整。</p>}
    {group ? <>
      <div className="overnight-window-filter" role="group" aria-label="亏损预警核验范围">
        {tail && tabs.map(t => <button type="button" key={t} aria-pressed={t === tab} onClick={() => setTab(t)}>{t}</button>)}
        {groups.map(g => <button type="button" key={g.costBps} aria-pressed={group === g}
          onClick={() => setCost(g.costBps)}>{tail ? '往返' : '卖出'} {g.costBps} bp</button>)}
        <span>{group.start} — {group.end} · 至少 8 个训练日 · 核验 {group.days} / {group.windows} 日，{group.samples} / {group.predictions} 条</span>
      </div>
      <div className="on-quality" aria-label="亏损概率误差">
        <div><small>实际亏损 ≥ 2%</small><b>{rate(group.actual)}</b></div>
        <div><small>历史基准 Brier</small><b>{group.brier?.prior.toFixed(5) ?? '待核验'}</b></div>
        <div><small>收益分布 Brier</small><b>{group.brier?.loss.toFixed(5) ?? '待核验'}</b></div>
        <div><small>直接分类 Brier · 越低越好</small><b>{group.brier?.direct.toFixed(5) ?? '待核验'}</b></div>
      </div>
      {!tail || tab === '候选来源' ? <Buckets group={group} /> : tab === '整手模拟'
        ? group.accounts?.length ? <ShadowAccounts books={group.accounts} labels={methods} /> : <p>尚无整手账户记录。</p>
        : group.comparison && <Changes cohort={study.origin + cutoff + group.costBps} data={group.comparison} />}
    </> : <p>{cutoff} 暂无{study.origin === 'FORWARD' ? '前向冻结' : '历史回放'}的亏损预警，等待有效训练和预测样本。</p>}
  </>;
}
