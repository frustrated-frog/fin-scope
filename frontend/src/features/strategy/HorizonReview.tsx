import {
  pct, ratio, signed, tone, type Ready, type Rule, type Supplement,
} from './longHorizonReport';

type Item = Supplement['strategies'][string];
const variantNames: Record<string, string> = {
  MISSING_LOW: '缺估值给最低分', MISSING_HIGH: '缺估值给最高分',
  EP_ONLY: '仅加盈价比', ROE_PROXY_ONLY: '仅加盈利能力',
};

function Row({ name, net, passive }: { name: string; net: number; passive: number }) {
  const gap = net - passive;
  return <tr><th scope="row">{name}</th>
    <td className={tone(net)}>{pct(net)}</td><td className={tone(passive)}>{pct(passive)}</td>
    <td className={tone(gap)}>{signed(gap)}</td>
  </tr>;
}

function Dependence({ report, rule, item }: { report: Ready; rule: Rule; item: Item }) {
  const d = item.dependence;
  const hold = report.study.periods.holdout;
  return <section className="lh-panel">
    <header><h4>{rule.name} · 原留出收益</h4><span>固定 {hold.start} 至 {hold.end}</span></header>
    <table aria-label="完整月份与尾段拆分">
      <thead><tr><th>口径</th><th>策略</th><th>510300</th><th>差值 / 百分点</th></tr></thead>
      <tbody>
        <Row name={'完整月至 ' + d.completeThrough} net={d.completeNet} passive={d.completePassive} />
        {d.partialDays > 0 && <Row name={'最后未满月 · ' + d.partialDays + ' 日'}
          net={d.partialNet} passive={d.partialPassive} />}
        <Row name="留出全段" net={rule.windows.holdout.net} passive={hold.passive} />
        {d.leaderCount > 0 && <Row name={'扣除前 ' + d.leaderCount + ' 项正贡献'} net={d.withoutLeaders}
          passive={hold.passive} />}
      </tbody>
    </table>
    <p>两段收益复合。完整月用于检验，未满月只计入区间结果。扣除正贡献仅作损益拆分，未重新分配仓位。</p>
    <p>{([['上涨', d.up], ['下跌', d.down]] as const).map(([label, r]) =>
      <span key={label}>沪深 300 {label} {r.days} 日，{r.strategy != null && r.passive != null
        ? `策略日均 ${pct(r.strategy, 3)}，510300 日均 ${pct(r.passive, 3)}。` : '缺少可比样本。'}</span>)}
      {d.trackingError != null && <> 按 242 日折算，较 510300 的年化跟踪误差 {ratio(d.trackingError)}。</>}</p>
  </section>;
}

function Challenge({ supplement, active }: { supplement: Supplement; active: string }) {
  const { challenge, strategies } = supplement;
  const rows = [
    { name: 'L1 量价基础', row: strategies.L1.windows[active] },
    { name: 'L4 原权重', row: strategies.L4.windows[active] },
    ...Object.entries(challenge.variants).map(([key, v]) => ({
      name: variantNames[key], row: v.windows[active],
    })),
  ];
  const samples = Object.entries(challenge.coverage).filter(([year]) => {
    if (active === 'full') {
      return true;
    }
    if (active === 'development') {
      return year < '2024';
    }
    if (active === 'validation') {
      return year === '2024';
    }
    return active === 'holdout' ? year >= '2025' : year === active;
  }).map(([, row]) => row);
  const total = (key: keyof typeof samples[number]) => samples.reduce((n, r) => n + r[key], 0);
  return <section className="lh-panel">
    <header><h4>L4 估值拆分 · 所选区间</h4><span>同一公告校准口径 · 事后探索</span></header>
    <table aria-label="L4 估值缺失与成分敏感度">
      <thead><tr><th>规则</th><th>收益</th><th>最大回撤</th><th>成交 / 笔</th><th>账本</th></tr></thead>
      <tbody>{rows.map(({ name, row }) => <tr key={name}>
        <th scope="row">{name}</th><td className={tone(row.net)}>{pct(row.net)}</td>
        <td className={tone(row.drawdown)}>{pct(row.drawdown)}</td><td>{row.fills}</td>
        <td>{row.pending ? '待核' : '无标记'}</td>
      </tr>)}</tbody>
    </table>
    <p>{total('eligible').toLocaleString('zh-CN')} 个合格股月里有 {total('missing')} 个缺整行估值，
      L4 选中 {total('missingSelected')} 个。按成交月归组，同一股票跨月重复计数。</p>
    <p>极端赋分只针对整行缺失。单项拆分时，保留的估值因子与 L1 各占一半。结果只用于解释敏感度。</p>
  </section>;
}

export function HorizonReview({ report, rule, active }: { report: Ready; rule: Rule; active: string }) {
  const s = report.supplement;
  if (!s) {
    return <p role="status">该截点没有可用的独立复核档案。原回放和检验结论保持不变。</p>;
  }
  const item = s.strategies[rule.key];
  const row = item.windows[active];
  const original = rule.windows[active];
  const period = report.study.periods[active];
  return <>
    <div className="lh-pair">
      <Dependence report={report} rule={rule} item={item} />
      <section className="lh-panel">
        <header><h4>{rule.name} · 所选区间公告校准</h4><span>独立重放 · 已扣成本</span></header>
        <table aria-label="原值与公告校准值">
          <thead><tr><th>账本</th><th>收益</th><th>最大回撤</th><th>成交 / 笔</th><th>异常</th></tr></thead>
          <tbody>{([['首次封存', original], ['校准后', row]] as const).map(([label, v]) =>
            <tr key={label}><th scope="row">{label}</th><td className={tone(v.net)}>{pct(v.net)}</td>
              <td className={tone(v.drawdown)}>{pct(v.drawdown)}</td><td>{v.fills}</td>
              <td>{v.pending ? '待核' : '无标记'}</td></tr>)}</tbody>
        </table>
        <p>收益变化 <strong>{signed(row.delta, 3)} 个百分点</strong>。分红按公告合计金额重算，应收按税后 80% 估计。
          本段另有 {row.basisGaps} 笔除息基数差异。</p>
        <p>首次检验结束后才核对分配公告并重放所有账户。前段资产变化可能影响后续委托。原始检验判定保持不变。</p>
        <p>原档 <code>{report.digest.slice(0, 12)}</code> · 复核 <code>{s.digest.slice(0, 12)}</code></p>
      </section>
    </div>
    <div className="lh-pair">
      <Challenge supplement={s} active={active} />
      <section className="lh-panel lh-notices">
        <header><h4>分配公告 · 全部策略</h4><span>元 / 股，含税 · 高亮所选区间</span></header>
        <table aria-label="公司分红公告核对">
          <thead><tr><th>公司与来源</th><th>除息日</th><th>原数据</th><th>公告合计</th></tr></thead>
          <tbody>{s.notices.map(n => <tr key={n.ex + n.code} data-in-period={period.start <= n.ex && n.ex <= period.end}>
            <th scope="row"><a href={n.url} target="_blank" rel="noreferrer">{n.code} {n.name} ↗</a></th>
            <td>{n.ex}</td><td>{n.original ?? '缺失'}</td><td>{n.cash}</td>
          </tr>)}</tbody>
        </table>
        <p>只核对主账户中发生的缺失和金额冲突。原账遇到冲突时未计入分红。公告链接需联网打开。</p>
      </section>
    </div>
  </>;
}
