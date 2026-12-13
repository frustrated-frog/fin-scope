import type { ConditionStatus, MarketReading, ScenarioCondition } from './useMarketReading';

const labels: Record<ConditionStatus, string> = { MET: '已触发', NOT_MET: '未触发', UNAVAILABLE: '不可比' };
const metrics: Record<string, string> = {
  ADVANCE_RATIO: '上涨占比', MEDIAN_RETURN: '涨跌中位数', TOTAL_AMOUNT: '成交额',
  ADVANCE_AMOUNT_RATIO: '上涨成交额占比', MA20_RATIO: 'MA20 上方占比'
};

function Condition({ condition, name }: { condition: ScenarioCondition; name: string }) {
  return <p><b>{name} · {metrics[condition.metric] ?? condition.metric}{condition.direction === 'RISE' ? '上升' : '下降'}</b>
    {condition.explanation.detail}</p>;
}

export function ScenarioReview({ reading }: { reading: MarketReading }) {
  const prior = reading.previousScenarios?.filter(row => row.sourceDate < reading.businessDate) ?? [];
  const next = reading.status === 'READY' ? reading.report?.scenarios ?? [] : [];
  return <section className="mp-review-log" aria-label="情景核验">
    <header><h3>前次研判核验</h3><span>截至 {reading.businessDate} · 逐项检查条件，单项触发不代表整条判断成立</span></header>
    {prior.length ? prior.map((row, i) => (
      <article key={`${row.sourceDate}-${i}`}>
        <h4><time>{row.sourceDate}</time>{row.title}</h4>
        <p><b data-result={row.confirmation}>支持条件 · {labels[row.confirmation]}</b>{row.confirmationDetail}</p>
        <p><b data-result={row.invalidation}>失效条件 · {labels[row.invalidation]}</b>{row.invalidationDetail}</p>
      </article>
    )) : <p>没有在所选日前生成、可供核验的前次情景。</p>}
    {next.length > 0 && <>
      <header><h3>AI 提出的后续情景</h3><span>相对 {reading.businessDate} 的观察方向 · 待下次快照核验</span></header>
      {next.map((row, i) => (
        <article key={i}>
          <div><h4>{row.thesis.title}</h4><p>{row.thesis.detail}</p></div>
          <Condition name="支持" condition={row.confirmation} />
          <Condition name="失效" condition={row.invalidation} />
        </article>
      ))}
    </>}
  </section>;
}
