import { useState } from 'react';
import { percent } from './OvernightHorizons';
import type { ShadowSummary } from './overnightShadowTypes';
import type { OvernightAutomationJob } from './overnightTypes';

const rate = (value?: number | null) => value == null ? '无样本' : `${(value * 100).toFixed(1)}%`;

export function ContinuationRanking({ job, onSelect }: {
  job: OvernightAutomationJob; onSelect: (code: string) => void;
}) {
  const [byDirection, setByDirection] = useState(false);
  const experiment = job.shadowStudy?.continuation;
  if (!experiment) {
    return null;
  }
  const directions = experiment.direction.rows;
  const sortByProbability = byDirection || !experiment.ranking?.length;
  const rows = sortByProbability
    ? [...directions].sort((a, b) => b.calibrated - a.calibrated || a.code.localeCompare(b.code))
    : experiment.ranking ?? [];
  return <>
    <div className="overnight-window-filter" role="group" aria-label="量价排序依据">
      <button type="button" aria-pressed={!sortByProbability} disabled={!experiment.ranking?.length}
        onClick={() => setByDirection(false)}>10:00 扣费排名</button>
      <button type="button" aria-pressed={sortByProbability} onClick={() => setByDirection(true)}>收盘上涨概率</button>
      <span>核验 {directions.filter(r => !r.fallback).length} / {directions.length} 只 · 补充关注 {directions.filter(r => r.supplement).length} 只</span>
    </div>
    <p>保留原概率 ≥ 50% 的股票，本周量价概率 ≥ {rate(experiment.threshold)} 时补充关注。相对成交额为近 30 分钟与过去 5 日同期均值之比。未通过特征核验时沿用原概率和原扣费名次。</p>
    <table><thead><tr><th>排名 / 股票</th><th>次日收盘上涨概率</th><th>关注来源</th><th>距日内高点</th><th>近 15 分钟</th><th>相对成交额</th></tr></thead>
      <tbody>{rows.map((row, index) => <tr key={row.reportId}>
        <th><button type="button" onClick={() => onSelect(row.code)}>
          {index + 1}　{job.candidates?.find(item => item.instrumentCode === row.code)?.instrumentName ?? row.code}
        </button><small>{row.code}</small></th>
        <td>{rate(row.calibrated)}{row.fallback && ' · 原值'}</td>
        <td>{row.supplement ? '补充关注' : row.watch ? '原预测' : '未入选'}</td>
        <td data-change={Math.sign(row.drawdown ?? 0)}>{percent(row.drawdown)}</td>
        <td data-change={Math.sign(row.last15 ?? 0)}>{percent(row.last15)}</td>
        <td>{row.relativeAmount == null ? '未核验' : `${row.relativeAmount.toFixed(2)} 倍`}</td>
      </tr>)}</tbody>
    </table>
  </>;
}

export function ContinuationPerformance({ study, cutoff }: { study: ShadowSummary; cutoff: string }) {
  const d = study.continuationDirections?.find(row => row.cutoff === cutoff);
  const audit = study.continuationAudits?.[cutoff];
  if (!d || !audit) {
    return <p>{audit ? '等待次日收盘结算。' : '暂无可核验的周度模型与按时冻结的预测。'}</p>;
  }
  const test = audit.holdout;
  const methods = [['original', '原概率 ≥ 50%'], ['fixed', '量价概率 ≥ 50%'], ['shadow', '原名单 ＋ 补充关注']] as const;
  return <>
    <div className="on-quality" aria-label="上涨识别概览">
      <div><small>{cutoff} · {d.days} 日 · 特征核验</small><b>{d.count - (d.fallback ?? 0)} / {d.count} 条</b></div>
      <div><small>实际上涨 / 新增关注</small><b>{d.addedUp} / {d.added} 条</b></div>
      <div><small>上涨识别率 · 原值 → 合并</small><b>{rate(d.originalRecall)} <i>→</i> <em>{rate(d.shadowRecall)}</em></b></div>
      <div><small>Brier 误差 · 原值 → 量价</small><b>{d.original.toFixed(4)} <i>→</i> <em>{d.shadow.toFixed(4)}</em></b></div>
    </div>
    <table aria-label="上涨识别对照"><thead><tr>
      <th>次日收盘方向</th><th>关注占比</th><th>上涨识别率 · {d.recallDays} 日</th><th>关注中实际上涨</th><th>未涨中误报</th>
    </tr></thead><tbody>{methods.map(([key, label]) => <tr key={key}>
      <th>{label}</th><td>{rate(d[`${key}CallRate`])}</td><td>{rate(d[`${key}Recall`])}</td>
      <td>{rate(d[`${key}Precision`])} · {d[`${key}PrecisionDays`]} 日</td><td>{rate(d[`${key}FalsePositive`])}</td>
    </tr>)}</tbody></table>
    <div className="on-blend-stats">
      <span>实际上涨率 <b>{rate(d.actualUp)}</b></span>
      <span>沿用原值 <b>{d.fallback ?? 0} 条</b></span>
      {cutoff !== '15:00' && <span>概率前三上涨占比（{d.topDays ?? 0} / {d.topWindows ?? 0} 日） <b>{rate(d.originalTop)} → {rate(d.shadowTop)}</b></span>}
      <span>最近一周补充门槛 <b>{rate(audit.threshold)}</b></span>
    </div>
    <p>日均等权，分母为零的日期不计。保留原名单并按每周门槛增补，识别率只会持平或上升，请同时看误报。Brier 只衡量概率，越低越好。</p>
    <details className="on-continuation-audit">
      <summary>最近一期训练 {audit.trainingDays} 日 · {audit.samples.toLocaleString('zh-CN')} 条 · 校准 {audit.calibrationDays} 日 · 查看研究池留出检验</summary>
      <p>档案发布于 {audit.createdAt.slice(0, 16).replace('T', ' ')}，标签截至 {audit.labelsThrough.slice(0, 10)}。
        每日最少 20 只，至少 80 个训练日。门槛要求量价模型在校准期前半段与后半段的误报率均不超过 25%，未来可能超出。</p>
      <p>{test.start} — {test.end} · {test.days} 日 / {test.samples} 条。按更早资料独立拟合，量价门槛 {rate(test.threshold)}，
        实际上涨率 {rate(test.upRate)}，识别率 {rate(test.recall)}，入选上涨率 {rate(test.precision)}，误报率 {rate(test.falsePositive)}，Brier {test.brier.toFixed(4)}。
        {test.topExcess != null && `次日 10 点前三较研究池日均差额 ${percent(test.topExcess)}（${test.rankDays} 日）。`}
        研究池与自动候选分开统计，未计入前向业绩。</p>
    </details>
  </>;
}
