type Sample = {
  start: string;
  end: string;
  days: number;
  maxStocks: number;
  net: number;
  baseline: number;
  benchmark: number;
  maximumDrawdown: number;
  dailyVolatility?: number | null;
  baselineDailyVolatility?: number | null;
  carriedMarks: number;
};

type DailyStudy = {
  family: string;
  name: string;
  hypothesis: string;
  originalMethod: string;
  adaptation: string;
  falsifier: string;
  controlDescription: string;
  source: string;
  development?: Sample;
  holdout?: Sample;
  forward?: { id: number; day: string; days: number; net: number; excess: number | null }[];
  funding?: { amount: number; reason: string };
  execution?: { development?: ExecutionSample; holdout?: ExecutionSample };
  quoteAudit?: ExecutionSample & { officialClosesAdded: number };
  versions: { id: number; capital: number; status?: string;
    exposure?: { targetHeld: number; targetCount: number; deviation: number; stale: number };
    plan?: { day: string; orders: number; targets: number; belowLot: number; missingRaw: number; belowLotWeight?: number } }[];
  error?: string;
  notice?: string;
  review?: string;
  supplementalReview?: string;
};

type ExecutionLeg = {
  net: number | null;
  fees: number;
  fills: number;
  observedOpening: number;
  requested: number;
  staleMarks: number;
  unresolvedActionDays: number;
  meanDeviation: number | null;
  averageTargetHeld: number | null;
};

type ExecutionSample = {
  capital: number;
  strategy: ExecutionLeg;
  control: ExecutionLeg;
  dailyVolatility?: number | null;
  baselineDailyVolatility?: number | null;
};

export type CrossCampaign = {
  id: number;
  day: string;
  message: string;
  sourceJob?: number | null;
  studies: DailyStudy[];
};

function percent(value: number) {
  return (value > 0 ? '+' : '') + (100 * value).toFixed(2) + '%';
}

export function CrossSectionResearch({ campaigns, onAccount }: {
  campaigns: CrossCampaign[];
  onAccount?: (id: number) => void;
}) {
  if (!campaigns.length) return null;
  return <article className="rw-panel" aria-label="沪深日频策略研究">
    <header><strong>沪深日频策略研究</strong><span>每日证券名单 · 论文方法与本地对照</span></header>
    {campaigns.map(batch => <section key={batch.id}>
      <p>{batch.day} · 研究 #{batch.id}{batch.sourceJob && ` · 沿用研究 #${batch.sourceJob} 源码`} · {batch.message}</p>
      {batch.studies.map(study => <details key={study.family}>
        <summary>{study.name} · {study.versions.length ? '前向研究' : '探索中'}</summary>
        <p>{study.hypothesis}。证伪条件 {study.falsifier}</p>
        <p>{study.originalMethod} <a href={study.source} target="_blank" rel="noreferrer">原始论文</a></p>
        <p>{study.adaptation}。对照 {study.controlDescription}</p>
        {study.funding && <p>虚拟研究本金 {study.funding.amount.toLocaleString('zh-CN')} 元 · {study.funding.reason}</p>}
        {study.error && <p>{study.error}</p>}
        {study.notice && <p>{study.notice}</p>}
        {study.review && <p>留出评议 · {study.review}</p>}
        {study.supplementalReview && <p>补充评议 · {study.supplementalReview}</p>}
        {study.holdout && <>
          <p>历史信号筛查采用滞后一日收盘、可分割仓位及比例成本。</p>
          <table>
            <thead><tr>{['区间', '日期', '最大截面', '估算扣费收益', '去掉因子后', '沪深 300', '最大回撤', '日波动率（策略／对照）', '沿用旧价次数'].map(label =>
              <th key={label}>{label}</th>)}</tr></thead>
            <tbody>{([['开发段', study.development], ['留出段', study.holdout]] as const).map(([label, row]) => row && <tr key={label}>
              <th>{label}</th><td>{row.start} 至 {row.end} · {row.days} 日</td><td>{row.maxStocks} 只</td>
              <td>{percent(row.net)}</td><td>{percent(row.baseline)}</td><td>{percent(row.benchmark)}</td>
              <td>{percent(row.maximumDrawdown)}</td>
              <td>{row.dailyVolatility == null || row.baselineDailyVolatility == null ? '—' :
                (100 * row.dailyVolatility).toFixed(2) + '%／' + (100 * row.baselineDailyVolatility).toFixed(2) + '%'}</td>
              <td>{row.carriedMarks}</td>
            </tr>)}</tbody>
          </table>
        </>}
        {study.execution?.holdout && <>
          <p>可执行回放使用次日首根未复权五分钟行情、整手和实际模拟费率。缺报价与未核验公司行为单列。</p>
          <table aria-label="整手可执行回放">
            <thead><tr>{['区间／组合', '扣费收益', '日波动率', '成交', '费用 / 元', '开盘报价覆盖', '沿用旧价', '公司行为未核验', '平均目标偏离'].map(label =>
              <th key={label}>{label}</th>)}</tr></thead>
            <tbody>{([['开发段', study.execution.development], ['留出段', study.execution.holdout],
              ['补核行情后的留出段', study.quoteAudit]] as const)
              .flatMap(([label, sample]) => sample ? (['strategy', 'control'] as const).map(side => {
                const row = sample[side];
                const vol = side === 'strategy' ? sample.dailyVolatility : sample.baselineDailyVolatility;
                return <tr key={label + side}>
                  <th>{label} · {side === 'strategy' ? '策略' : '对照'}</th>
                  <td>{row.net == null ? '缺可用行情' : percent(row.net)}</td>
                  <td>{vol == null ? '—' : (100 * vol).toFixed(2) + '%'}</td><td>{row.fills}</td>
                  <td>{row.fees.toLocaleString('zh-CN', { maximumFractionDigits: 2 })}</td>
                  <td>{row.observedOpening}/{row.requested}</td><td>{row.staleMarks}</td>
                  <td>{row.unresolvedActionDays}</td>
                  <td>{row.meanDeviation == null ? '—' : (100 * row.meanDeviation).toFixed(2) + '%'}</td>
                </tr>;
              }) : [])}</tbody>
          </table>
        </>}
        {study.versions.map(version => <p key={version.id}>
          <button onClick={() => onAccount?.(version.id)}>
            {version.capital.toLocaleString('zh-CN')} 元模拟账户 #{version.id}
          </button>
          {' '}{version.status}
          {version.plan && <span> · {version.plan.day} 冻结 {version.plan.orders} 笔委托
            · {version.plan.belowLot} 只预算不足一手 · {version.plan.missingRaw} 只缺未复权收盘</span>}
          {version.exposure && <span> · 实持目标 {version.exposure.targetHeld}/{version.exposure.targetCount}
            · {version.exposure.stale ? `缺 ${version.exposure.stale} 只估值` : `权重偏离 ${(100 * version.exposure.deviation).toFixed(2)}%`}</span>}
        </p>)}
        {!!study.versions.length && (study.forward?.length ? study.forward.map(row => <p key={row.id}>
          #{row.id} · {row.day} · {row.days} 个共同收盘日 · 扣费收益 {percent(row.net)}
          {row.excess != null && ' · 较沪深 300 ' + percent(row.excess).slice(0, -1) + ' 个百分点'}
        </p>) : <p>{study.versions.length > 1 ? '等待对照账户的首个共同收盘。' : '等待前向账户的首个有效收盘。'}</p>)}
      </details>)}
    </section>)}
  </article>;
}
