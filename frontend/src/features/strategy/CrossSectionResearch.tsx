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
  versions: { id: number; capital: number; status?: string;
    plan?: { day: string; orders: number; targets: number; belowLot: number; missingRaw: number } }[];
  error?: string;
  review?: string;
  supplementalReview?: string;
};

export type CrossCampaign = {
  id: number;
  day: string;
  message: string;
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
      <p>{batch.day} · 研究 #{batch.id} · {batch.message}</p>
      {batch.studies.map(study => <details key={study.family}>
        <summary>{study.name} · {study.versions.length ? '前向研究' : '探索中'}</summary>
        <p>{study.hypothesis}。证伪条件 {study.falsifier}</p>
        <p>{study.originalMethod} <a href={study.source} target="_blank" rel="noreferrer">原始论文</a></p>
        <p>{study.adaptation}。对照 {study.controlDescription}</p>
        {study.error && <p>{study.error}</p>}
        {study.review && <p>留出评议 · {study.review}</p>}
        {study.supplementalReview && <p>补充评议 · {study.supplementalReview}</p>}
        {study.holdout && <>
          <p>历史筛查使用滞后一日收盘、可分割仓位及比例成本，整手成交与最低佣金见前向账户。</p>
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
        {study.versions.map(version => <p key={version.id}>
          <button onClick={() => onAccount?.(version.id)}>
            {version.capital.toLocaleString('zh-CN')} 元模拟账户 #{version.id}
          </button>
          {' '}{version.status}
          {version.plan && <span> · {version.plan.day} 冻结 {version.plan.orders} 笔委托
            · {version.plan.belowLot} 只预算不足一手 · {version.plan.missingRaw} 只缺未复权收盘</span>}
        </p>)}
        {!!study.versions.length && (study.forward?.length ? study.forward.map(row => <p key={row.id}>
          #{row.id} · {row.day} · {row.days} 个共同收盘日 · 扣费收益 {percent(row.net)}
          {row.excess != null && ' · 较沪深 300 ' + percent(row.excess).slice(0, -1) + ' 个百分点'}
        </p>) : <p>等待双本金账户的首个共同收盘。</p>)}
      </details>)}
    </section>)}
  </article>;
}
