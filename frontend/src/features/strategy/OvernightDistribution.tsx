import { useState } from 'react';
import { horizonLabels, percent } from './OvernightHorizons';
import { HoldingRegime } from './OvernightRegime';
import { ShadowAccounts } from './OvernightShadowAccounts';
import type { DistributionGroup, DistributionRow, DistributionStudy, ShadowSummary, TimingRank } from './overnightShadowTypes';
import type { ExitHorizon, OvernightAutomationJob } from './overnightTypes';

const labels = { direction: '原方向榜', expected: '期望净收益', score: '风险调整' };
const arms = ['direction', 'expected', 'score'] as const;
const horizons = Object.keys(horizonLabels) as ExitHorizon[];
const rate = (v: number) => `${(100 * v).toFixed(1)}%`;
const delta = (v: number) => `${v > 0 ? '+' : ''}${(100 * v).toFixed(3)}`;
const rule = '风险调整分从期望净收益中减去亏损超过 2% 部分的期望值，仅用于排序。';

function ExitButtons({ target, select }: { target: ExitHorizon; select: (h: ExitHorizon) => void }) {
  return <><b>次日退出</b>{horizons.map(h => <button key={h} type="button" aria-pressed={target === h}
    onClick={() => select(h)}>{horizonLabels[h]}</button>)}</>;
}

function ForecastTable({ rows, job, onSelect, review = false }: {
  rows: DistributionRow[]; job?: OvernightAutomationJob; onSelect?: (code: string) => void; review?: boolean;
}) {
  const tail = !!onSelect;
  return <table aria-label="净收益分布明细"><thead><tr><th>{tail ? '排名 / 股票' : '股票'}</th><th>期望净收益</th>
    <th>第 10 分位</th><th>中位数</th><th>第 90 分位</th><th>盈利概率</th><th>亏损 ≥ 2% 概率</th>
    {tail && <th>风险调整分</th>}{review && <th>实际净收益</th>}</tr></thead>
    <tbody>{rows.map((r, i) => <tr key={r.reportId}>
      <th>{onSelect ? <><button type="button" onClick={() => onSelect(r.code)}>
        {i + 1}　{job?.candidates?.find(c => c.instrumentCode === r.code)?.instrumentName ?? r.code}
      </button><small>{r.code}{r.direction == null && ' · 不计入配对'}</small></> : r.code}</th>
      {[r.expected, r.p10, r.median, r.p90].map((n, j) => <td key={j} data-change={Math.sign(n)}>{percent(n)}</td>)}
      <td>{rate(r.profit)}</td><td>{rate(r.loss)}</td>
      {tail && <td>{percent(r.score)}</td>}
      {review && <td data-change={Math.sign(r.actual ?? 0)}>{r.actual == null ? '待核验' : percent(r.actual)}</td>}
    </tr>)}</tbody></table>;
}

export function DistributionRanking({ data, job, onSelect }: {
  data: DistributionStudy; job: OvernightAutomationJob; onSelect: (code: string) => void;
}) {
  const [target, setTarget] = useState<ExitHorizon>('10:00');
  const fit = data.targets[target];
  return <>
    <div className="overnight-window-filter" role="group" aria-label="分布退出时点">
      <ExitButtons target={target} select={setTarget} />
      {fit && <span>训练 {fit.days} 日 / {fit.samples} 条 · 结算截至 {fit.through?.slice(0, 16).replace('T', ' ') ?? '暂无'}</span>}
    </div>
    {fit?.rows?.length ? <>
      <ForecastTable rows={fit.rows} job={job} onSelect={onSelect} />
      <p>{rule} 表中保留仅有历史方向比例的股票，三榜配对时剔除。第 10 和第 90 分位之间预计覆盖 80% 的结果。</p>
    </> : <p>{fit ? `至少需要 ${fit.minimumDays} 个训练日，当前 ${fit.days} 日。` : '该时点未冻结收益分布。'}</p>}
  </>;
}

export function HoldingDistribution({ job, code, reportId }: {
  job: OvernightAutomationJob; code: string; reportId?: string | null;
}) {
  const study = job.shadowStudy;
  const data = study?.distribution;
  const direct = study?.lossGuard?.status === 'READY'
    ? study.lossGuard.rows.find(r => r.reportId === reportId && r.code === code) : undefined;
  const regime = <HoldingRegime job={job} code={code} reportId={reportId} />;
  if (!data) {
    return <>{study?.distributionError && <p>该持仓未能计算收益分布。</p>}{regime}</>;
  }
  return <section className="overnight-factor-panel" aria-label="持仓净收益分布">
    <header><b>持仓净收益分布 · {study.origin === 'LATE' ? '超时回看' : '冻结实验'}</b>
      <span>相对当日收盘 · 卖出成本 {data.costBps} bp</span></header>
    {regime}
    {direct && <p>次日 10:00 亏损 ≥ 2% · 直接分类 {rate(direct.direct)} · 收益分布 {rate(direct.loss)} · 仅供研究</p>}
    {study.lossGuardError && <p>该持仓未能计算亏损预警。</p>}
    <table><thead><tr><th>次日</th><th>训练日</th><th>期望净收益</th><th>第 10 至 90 分位</th><th>盈利概率</th><th>亏损 ≥ 2% 概率</th></tr></thead>
      <tbody>{horizons.map(t => {
        const fit = data.targets[t];
        const r = fit?.rows?.find(v => v.code === code && v.reportId === reportId);
        return <tr key={t}><th>{horizonLabels[t]}</th><td>{fit?.days ?? '—'}</td>
          {r ? <><td data-change={Math.sign(r.expected)}>{percent(r.expected)}</td><td>{percent(r.p10)} 至 {percent(r.p90)}</td>
            <td>{rate(r.profit)}</td><td>{rate(r.loss)}</td></> :
            <td colSpan={4}>{fit && fit.days < fit.minimumDays ? `训练不足 ${fit.minimumDays} 日` : '无对应冻结报告'}</td>}
        </tr>;
      })}</tbody></table>
  </section>;
}

function TimingComparison({ rank }: { rank: TimingRank }) {
  return <details className="on-continuation-audit">
    <summary>14:30 与 14:45 同日对照 · 前 {rank.k} 名 · 配对 {rank.paired} / {rank.windows} 日 · 可拆分 {rank.splitDays} 日</summary>
    {rank.paired ? <>
      <p>{rank.start} — {rank.end} · 同一退出时点和费率，六份名单均完整核验。差额按 14:45 减 14:30 计算。</p>
      <table aria-label="同日两次尾盘排名"><thead><tr><th>日均净收益</th><th>14:30</th><th>14:45</th><th>差额 / 百分点</th>
        <th>14:45 领先</th><th>去最佳日差额 / 百分点</th><th>日均重合 / 只</th></tr></thead>
        <tbody>{arms.map(key => {
          const m = rank[key];
          if (!m) {
            return null;
          }
          return <tr key={key}><th>{labels[key]}</th>
            <td data-change={Math.sign(m.early)}>{percent(m.early)}</td><td data-change={Math.sign(m.late)}>{percent(m.late)}</td>
            <td data-change={Math.sign(m.late - m.early)}>{delta(m.late - m.early)}</td><td>{m.wins} / {rank.paired} 日</td>
            <td>{m.withoutBest == null ? '样本不足' : delta(m.withoutBest)}</td><td>{m.overlap.toFixed(2)}</td></tr>;
        })}</tbody></table>
      {rank.splitDays ? <>
        <p>以下 {rank.splitDays} 日可按相同名单拆分。将 14:30 名单的入场时间从 14:35 推迟到 14:50，再换成 14:45 名单，退出时间不变。</p>
        <table aria-label="入场时间与换股差额"><thead><tr><th>固定名单对照</th><th>原名单原时点</th><th>原名单推迟</th>
          <th>新名单新时点</th><th>推迟 / 百分点</th><th>换股 / 百分点</th><th>分钟重建 / 总条数</th><th>价格修订 / 条</th></tr></thead>
          <tbody>{arms.map(key => {
            const m = rank[key]?.split;
            if (!m) {
              return null;
            }
            return <tr key={key}><th>{labels[key]}</th>
              {[m.early, m.delayed, m.late].map((n, i) => <td key={i} data-change={Math.sign(n)}>{percent(n)}</td>)}
              {[m.delayed - m.early, m.late - m.delayed].map((n, i) => <td key={i} data-change={Math.sign(n)}>{delta(n)}</td>)}
              <td>{m.fromBars} / {rank.splitDays * rank.k}</td><td>{m.revised}</td></tr>;
          })}</tbody></table>
        <p>价格以首次结算为准。修订条数表示当前分钟开盘价与首次结算不同。无后一次结算时用本地五分钟线重建，缺价、一字价或退出价不一致的日期不拆分。仅作事后归因，未模拟成交。</p>
      </> : <p>缺少可核对的推迟入场价，暂不能拆分。</p>}
    </> : <p>暂无两个时点都能完整核验的交易日。</p>}
  </details>;
}

function RankComparison({ group, k, select, timing }: {
  group: DistributionGroup; k: number; select: (n: number) => void; timing?: TimingRank;
}) {
  const rank = group.ranks?.find(r => r.k === k);
  const base = rank?.direction;
  return <>
    <div className="overnight-window-filter" role="group" aria-label="收益分布排名范围">
      {group.ranks?.map(r => <button key={r.k} type="button" aria-pressed={r.k === k}
        onClick={() => select(r.k)}>前 {r.k} 名</button>)}
      {rank && <span>完整配对 {rank.paired} / {rank.windows} 日 · 仅比较三榜共同可评分的股票，缺价不补位</span>}
    </div>
    {rank && base ? <table aria-label="三榜同日净收益"><thead><tr><th>同日排名</th><th>日均净收益</th>
      <th>盈利占比</th><th>亏损 ≥ 2% 占比</th><th>较原榜 / 百分点</th><th>领先原榜</th><th>去最佳日差额 / 百分点</th></tr></thead>
      <tbody>{arms.map(key => {
        const arm = rank[key];
        if (!arm) {
          return null;
        }
        const diff = arm.net - base.net;
        return <tr key={key}><th>{labels[key]}</th><td data-change={Math.sign(arm.net)}>{percent(arm.net)}</td>
          <td>{rate(arm.profit)}</td><td>{rate(arm.loss)}</td>
          {key === 'direction' ? <><td>基准</td><td>—</td><td>—</td></> : <>
            <td data-change={Math.sign(diff)}>{delta(diff)}</td><td>{arm.wins} / {rank.paired} 日</td>
            <td data-change={Math.sign(arm.withoutBest ?? 0)}>{arm.withoutBest == null ? '样本不足' : delta(arm.withoutBest)}</td>
          </>}</tr>;
      })}</tbody></table> : <p>暂无三份榜单都能完整核验的交易日。</p>}
    <p>原方向榜按次日收盘相对决策价的上涨概率排序。{rule} 各组按决策后 5 分钟开盘价代理入场，逐日等权。</p>
    {timing && <TimingComparison rank={timing} />}
    {k === 3 && group.target === '10:00' && !!group.accounts?.length &&
      <ShadowAccounts books={group.accounts} labels={labels} />}
  </>;
}

function Calibration({ group }: { group: DistributionGroup }) {
  return group.model && group.prior ? <>
    <table aria-label="分布预测误差"><thead><tr><th>同日核验</th><th>均值绝对误差</th>
      <th>盈利 Brier</th><th>亏损 ≥ 2% Brier</th><th>分位损失</th><th>区间覆盖率</th></tr></thead>
      <tbody>{([['个股模型', group.model], ['同期历史分布', group.prior]] as const).map(([name, m]) =>
        <tr key={name}><th>{name}</th><td>{(100 * m.mae).toFixed(3)}%</td><td>{m.profitBrier.toFixed(5)}</td>
          <td>{m.lossBrier.toFixed(5)}</td><td>{m.pinball.toFixed(5)}</td><td>{rate(m.coverage)}</td></tr>)}</tbody></table>
    <p>逐日等权，按有结算价的个股核验。均值误差、Brier 和分位损失越低越好。第 10 至 90 分位的目标覆盖率为 80%。</p>
  </> : <p>该时点尚无已核验的净收益。</p>;
}

export function DistributionPerformance({ study, cutoff }: { study: ShadowSummary; cutoff: string }) {
  const [target, setTarget] = useState<ExitHorizon>('10:00');
  const [cost, setCost] = useState<number>();
  const [k, setK] = useState(3);
  const groups = study.distribution?.groups.filter(g => g.cutoff === cutoff && g.target === target) ?? [];
  const group = groups.find(g => g.costBps === cost) ?? groups[0];
  const tail = cutoff !== '15:00';
  return <>
    {study.distributionError && <p role="alert">部分收益分布未能核验，统计可能不完整。</p>}
    <div className="overnight-window-filter" role="group" aria-label="收益分布退出时点和费率">
      <ExitButtons target={target} select={setTarget} />
      {groups.map(g => <button type="button" key={g.costBps} aria-pressed={g === group}
        onClick={() => setCost(g.costBps)}>{tail ? '往返' : '卖出'} {g.costBps} bp</button>)}
      {group && <span>{group.start} — {group.end} · 核验 {group.days} / {group.windows} 日，{group.samples} / {group.predictions} 条</span>}
    </div>
    {group ? <>
      {tail && <RankComparison group={group} k={k} select={setK}
        timing={study.distribution?.timing?.find(t => t.target === target && t.costBps === group.costBps)?.ranks.find(r => r.k === k)} />}
      {!tail && <p>仅核验当时持仓，相对当日收盘价扣除卖出成本。各证券独立计算，不作买入排名。</p>}
      <Calibration group={group} />
      <details key={study.origin + cutoff} open={!tail} className="on-continuation-audit">
        <summary>最近一批 · {group.end} · {group.latest.length} 只 · 次日{horizonLabels[target]}</summary>
        <ForecastTable rows={group.latest} review />
      </details>
    </> : <p>{cutoff} 暂无次日{horizonLabels[target]}的{study.origin === 'FORWARD' ? '前向冻结' : '历史回放'}收益分布。</p>}
  </>;
}
