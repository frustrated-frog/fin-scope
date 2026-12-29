import { useState } from 'react';
import {
  money, pct, ratio, recipes, signed, tone, type Evaluation, type Outcome, type Period,
  type Phase, type PriorStudies, type Ready, type Rule,
} from './longHorizonReport';

const scenarios: Record<string, string> = {
  friction: '双倍佣金和滑点', delay: '晚一日成交', smaller: '缩小本金', larger: '放大本金',
};
const rejected: Record<string, string> = {
  NO_OPEN: '缺开盘或参考价', NO_VOLUME: '无前日成交量', BELOW_LOT: '不足一手', LIMIT: '开盘涨跌停',
  CAPACITY: '参与上限', T_PLUS_ONE: '当日不可卖', CASH: '资金不足', RISK: '风险警示或退市',
};
const flags: Record<string, string> = {
  UNVERIFIED: '登记日或条款待核', UNEXPLAINED: '参考价变化待核', CONFLICT: '分配与参考价冲突',
  WRITE_DOWN: '缺价减记', BASIS_GAP: '公告与参考价有差异',
};

function ScenarioRow({ row, capital, name, reference }: {
  row: Outcome; capital: number; name: string; reference: number;
}) {
  return <tr>
    <th scope="row">{name}</th><td>{money(capital)}</td>
    <td className={tone(row.net)}>{pct(row.net)}</td><td className={tone(row.net - reference)}>{signed(row.net - reference)}</td>
    <td className={tone(row.drawdown)}>{pct(row.drawdown)}</td><td>{ratio(row.exposure)}</td>
    <td>{ratio(row.costRate)}</td><td>{row.fills}</td><td>{row.pending > 0 ? '待核' : '无异常标记'}</td>
  </tr>;
}

export function ExecutionReview({ row, rule, period, capital }: {
  row: Evaluation; rule: Rule; period: Period; capital: number;
}) {
  const c = row.counts;
  const reasons = Object.keys(rejected).filter(k => c[k]).map(k => rejected[k] + ' ' + c[k] + ' 笔');
  return <>
    <section className="lh-panel">
      <header><h4>{rule.name} · 成交与压力测试</h4><span>收益差按同期 510300 含分配近似计算</span></header>
      <div className="lh-scroll"><table aria-label="相同目标下的压力测试"><thead><tr>
        <th>情景</th><th>初始本金 / 元</th><th>净收益</th><th>收益差 / 百分点</th><th>最大回撤</th>
        <th>平均仓位</th><th>成本占比</th><th>成交笔数</th><th>账务</th>
      </tr></thead>
        <tbody><ScenarioRow name="基准条件" row={row} capital={capital} reference={period.passive} />
          {row.stress && Object.entries(row.stress).map(([key, outcome]) =>
            <ScenarioRow key={key} name={scenarios[key]} row={outcome} capital={outcome.capital} reference={period.passive} />)}
        </tbody>
      </table></div>
      <p>{row.stress ? '压力组沿用基准组的选股名单，分别执行整手取整和费用扣除。' : '对照组只回放基准条件。'}
        成本占比为费用及滑点之和除以本段期初资产。</p>
    </section>
    <div className="lh-pair">
      <section className="lh-panel">
        <header><h4>成交结果</h4><span>每笔最多参与前日成交量的 1%</span></header>
        <p className="lh-highlight">期初 {money(row.opening)} 元 → 期末 {money(row.closing)} 元</p>
        <p>请求 {c.requested} 笔，成交 {row.fills} 笔，其中部分成交 {c.partial} 笔。未成交 {c.rejected} 笔。</p>
        <p>{reasons.length ? '未成交及部分成交原因包括' + reasons.join('、') + '。' : c.requested ? '所有委托均已完整成交。' : '本段无委托。'}</p>
        <p>佣金及税费 {money(row.fees)} 元，估计滑点 {money(row.slippage)} 元。双边换手 {row.turnover.toFixed(2)} 倍，按每日成交额除以前收权益后加总。</p>
        <p>平均持有 {row.averageHoldings.toFixed(1)} 只，个股最高权重 {ratio(row.maxWeight)}。</p>
      </section>
      <section className="lh-panel">
        <header><h4>逐股损益贡献</h4><span>正负各取前三 · 相对本段期初资产</span></header>
        <table aria-label="逐股损益贡献"><thead><tr><th>代码</th><th>损益 / 元</th><th>贡献 / 百分点</th></tr></thead>
          <tbody>{[...row.leaders, ...row.laggards].map(item => <tr key={item.code}>
            <th scope="row">{item.code}</th>
            <td className={tone(item.pnl)}>{item.pnl > 0 && '+'}{money(item.pnl)}</td>
            <td className={tone(item.contribution)}>{signed(item.contribution)}</td>
          </tr>)}</tbody>
        </table>
        {!row.leaders.length && !row.laggards.length && <p>本段无非零逐股损益。</p>}
      </section>
    </div>
    <section className="lh-panel">
      <header><h4>公司行为与估值</h4><span>本段新增应收股息 {money(row.receivable)} 元 · 不再投资</span></header>
      <p>公告入账 {c.actions} 次，其中参考价有差异 {c.basisGaps} 次。未核权益 {c.unresolved} 次，持仓缺成交 {c.stale} 个股票日，减记 {c.writeDowns} 次。</p>
      {row.issues.length > 0 && <>
        <p>优先列出未核事项，最多 10 条。参考价与公告有差异时可能涉及回购股不参与分派，仍需查原公告。</p>
        <table aria-label="分配与估值核对"><thead><tr><th>交易日</th><th>代码</th><th>核对结果</th><th>前收 / 元</th><th>参考价 / 元</th><th>权益变化 / 元</th></tr></thead>
          <tbody>{row.issues.map(item => <tr key={item.day + item.code + item.kind}>
            <td>{item.day}</td><td>{item.code}</td><td>{flags[item.kind]}</td>
            <td>{item.prior ?? '减记'}</td><td>{item.reference ?? '缺价'}</td>
            <td>{item.loss != null ? '−' + money(item.loss) : money(item.credited ?? 0)}</td>
          </tr>)}</tbody>
        </table>
      </>}
    </section>
  </>;
}

const filters = [['all', '全部'], ['loss', '净亏损'], ['below', '落后指数'], ['idle', '未成交'], ['pending', '有待核事项']];
const distinctFilters = [['distinct', '去重后'], ['longer', '去重后超 20 日'], ['wins', '去重后盈利且跑赢']];

function evidence(w: PriorStudies['rows'][number][Phase]) {
  if (w.pending) {
    return '待核';
  }
  if (!w.fills) {
    return w.targets === 0 ? '无交易目标' : '未成交';
  }
  if (w.sameAs != null) {
    return '同 #' + w.sameAs;
  }
  return w.distinct === false ? '曲线待核' : w.distinct ? '已计入' : '无标记';
}

export function PriorReview({ data }: { data: PriorStudies }) {
  const [phase, change] = useState<Phase>('holdout');
  const [filter, select] = useState('all');
  const [query, search] = useState('');
  const summary = data.summary[phase];
  const sample = summary.distinct;
  const rows = data.rows.filter(r => {
    const point = r[phase];
    return (r.name + ' #' + r.job).toLowerCase().includes(query.trim().toLowerCase()) &&
      (filter === 'all' || (filter === 'loss' && point.net < 0) || (filter === 'idle' && !point.fills) ||
        (filter === 'below' && point.net < point.benchmark) || (filter === 'pending' && point.pending) ||
        (point.distinct && (filter === 'distinct' || (filter === 'longer' && point.days > 20) ||
          (filter === 'wins' && point.net > Math.max(0, point.benchmark)))));
  }).sort((a, b) => a[phase].net - b[phase].net || b.job - a.job);
  return <section className="lh-panel lh-prior">
    <header><h4>原全市场日频研究 · 按任务原本金</h4>
      <nav aria-label="原研究分段">
        <button type="button" aria-pressed={phase === 'development'} onClick={() => change('development')}>开发段</button>
        <button type="button" aria-pressed={phase === 'holdout'} onClick={() => change('holdout')}>留出段</button>
      </nav>
    </header>
    {summary.count > 0 ? <>
      <p className="lh-highlight">共 {summary.count} 组，净亏损 {summary.losses} 组。加回显性费用后仍亏损 {summary.lossesWithoutFees} 组。
        落后沪深 300 的有 {summary.belowIndex} 组，未成交 {summary.idle} 组。</p>
      {sample && <p>有成交、无待核标记且净值可复核的不同路径共 <strong>{sample.count}</strong> 条，盈利且跑赢指数 {sample.wins} 条。
        其中超过 20 个交易日的 {sample.longer} 条，盈利且跑赢 {sample.longerWins} 条。未成交组中有 {sample.noTargets} 组无交易目标。</p>}
      <p>只有 {summary.intervals} 组不同起止日期，{summary.short} 组不超过 20 个交易日，{summary.pending} 组有待核事项。
        区间重叠，不能当作独立试验。加回显性费用未重新撮合。</p>
      <div className="lh-picker">
        <nav aria-label="筛选原研究">{(sample ? filters.concat(distinctFilters) : filters).map(([key, title]) => <button key={key} type="button"
          aria-pressed={filter === key} onClick={() => select(key)}>{title}</button>)}</nav>
        <input type="search" aria-label="查找研究名称或编号" placeholder="研究名称或编号" value={query} onChange={e => search(e.target.value)} />
        <small>显示 {rows.length} 组 · 按净收益升序</small>
      </div>
      <div className="lh-scroll"><table aria-label="原研究收益明细">
        <thead><tr><th>研究编号与名称</th><th>起止日期</th><th>天数</th><th>本金 / 元</th><th>净收益</th><th>超指数 / 百分点</th>
          <th>最大回撤</th><th>费用占比</th><th>成交</th><th>{sample ? '复核结果' : '账务'}</th></tr></thead>
        <tbody>{rows.map(r => {
          const w = r[phase];
          return <tr key={r.job + '/' + r.family}>
            <th scope="row" title={r.name}>#{r.job} {r.name}</th><td>{w.start} 至 {w.end}</td>
            <td>{w.days}</td><td>{money(w.capital)}</td><td className={tone(w.net)}>{pct(w.net)}</td>
            <td className={tone(w.net - w.benchmark)}>{signed(w.net - w.benchmark)}</td>
            <td className={w.drawdown == null ? undefined : tone(w.drawdown)}>{w.drawdown == null ? '未归档' : pct(w.drawdown)}</td>
            <td>{ratio(w.feeRate)}</td><td>{w.fills} 笔</td><td>{evidence(w)}</td>
          </tr>;
        })}</tbody>
      </table></div>
      {!rows.length && <p role="status">没有匹配的原研究，请调整筛选条件。</p>}
    </> : <p>没有带完整开发段和留出段的全市场日频执行档案。</p>}
    {sample && <p>同本金、日期、逐日策略净值和区间基准收益完全一致时，去重统计仅计入编号最大的可核任务。全部记录仍保留。</p>}
    <p>最多读取最近 {data.jobLimit} 个已完成任务。{data.truncated && '更早记录未计入。'}因数据缺失或日期冲突排除 {data.skipped} 个任务。</p>
  </section>;
}

export function ResearchNotes({ report }: { report: Ready }) {
  const { study, createdAt } = report;
  const c = study.coverage;
  const first = c.valuationCoverage[0];
  return <div className="lh-pair lh-notes">
    <section className="lh-panel">
      <header><h4>选股方法</h4><span>收盘定量 · 次交易日开盘近似成交</span></header>
      <p>月频组从当日沪深股票中选取连续 61 日成交、20 日均额至少 5,000 万元的股票，剔除风险警示、退市整理与异常价量。创业板和科创板在内。</p>
      {study.strategies.map(rule => <p key={rule.key}><strong>{rule.name}　</strong>{recipes[rule.key]}</p>)}
      <p>月末等额选 20 只，目标总仓位 95%。前 40 名老仓优先保留，与两只已选股票的 60 日收益相关系数均高于 0.65 时跳过。原日频规则单列三席。</p>
    </section>
    <section className="lh-panel">
      <header><h4>样本与证据</h4><span>{study.version}</span></header>
      <p>通达信盘后包 {c.first} 至 {c.last}，含预热 {c.sessions} 个交易日。沪深历史代码 {money(c.codes)} 个，逐日 {money(c.minListed)} 至 {money(c.maxListed)} 个，{money(c.absentAtEnd)} 个未出现在末日名单。</p>
      <p>东财分配记录 {money(c.distributions)} 条。送转按整股计，下一交易日可卖。股息保守预扣 20%，只计应收，未模拟实际到账。</p>
      {first && <p className="lh-warn">{first.day} 有 {first.listed} 只，估值缺 {first.missing} 只，其中 {first.absentAtEnd} 只未出现在末日名单。估值实验仅作探索。</p>}
      <p>2022 至 2023 年开发，2024 年验证，2025 年起留出。跨期不重置本金。留出为历史检验，冻结后的样本在「候选核验」单列。</p>
      <p>双边滑点万五，佣金万三且每笔至少 5 元，印花税和过户费按历史日期。整手、T+1、涨跌停和停牌约束保留。未模拟开盘排队。</p>
      <p>沪深 300 是价格指数。510300 以收盘价相对当日参考价复合，近似含分配回报。各候选还有 20 组同板块、相近成交额与价格的随机对照。</p>
      <p>至少 18 个完整留出月。相对 510300 做 10,000 次连续三月块重采样，四项检验做 Holm 校正。未通过的组合保留展示，研究不会启动账户。</p>
      <p>生成于 {createdAt.slice(0, 19).replace('T', ' ')} · 上海时间</p>
      <p title={report.digest}>报告摘要 <code>{report.digest.slice(0, 16)}</code>　账本 <code title={report.proof}>{report.proof.slice(0, 16)}</code></p>
    </section>
  </div>;
}
