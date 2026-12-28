import { useMemo, useState } from 'react';
import { validAnnualRisk } from './annualRiskReport';
import type { StartingMode } from './annualWindowReturns';
import { eras, periods, type Era, type IncomeReport } from './incomeReport';
import { money, pct, ratio, signed, tone } from './longHorizonReport';
import {
  conditions, monthlyDifferences, rules, scenarios, type Participation, type ParticipationPart,
} from './participationReport';
import { ParticipationMonths } from './ParticipationMonths';
import { ParticipationRisk } from './ParticipationRisk';
import { ParticipationSensitivity } from './ParticipationSensitivity';
import './ParticipationStudy.css';

const overview = {
  months: '涨跌归因', accounts: '六组回测', risk: '年度回撤', sensitivity: '时段依赖', evidence: '验收与检验',
};
type View = keyof typeof overview;
type Props = { part: ParticipationPart; fund: string };
const labels = { carry: '连续持仓', cash: '空仓重启' };

function MonthlyDifferences({ part }: { part: ParticipationPart }) {
  return <>
    <table aria-label="换股与减仓对月均净收益差的影响">
      <thead><tr><th>行情</th><th>月数</th><th>仅换股比原组</th><th>仅减仓比原组</th>
        <th>交互项</th><th>叠加比原组</th><th>叠加比仅换股</th><th>叠加比仅减仓</th></tr></thead>
      <tbody>{monthlyDifferences(part).map(({ label, count, effects }, i) =>
        <tr key={label} data-main={i === 0}><th scope="row">{label}</th><td>{count}</td>
          {effects ? (['stock', 'budget', 'interaction', 'both', 'vsStock', 'vsBudget'] as const).map(k =>
            <td key={k} className={tone(effects[k])}>{signed(effects[k], 3)}</td>) : <td colSpan={6}>无样本</td>}
        </tr>)}</tbody>
    </table>
    <p>相对原组，叠加收益差 = 仅换股差 + 仅减仓差 + 交互项。交互项包含持仓延续、整手和成本等影响。按月末强弱和次月涨跌分类，同一月份会出现在多行。</p>
  </>;
}

function MonthlyOutcomes({ part, fund, mode }: Props & { mode: StartingMode }) {
  const { up, down } = part.regimes;
  return <>
    <table aria-label="六组标准成本完整月和年度窗口">
      <thead><tr><th>规则</th><th>上涨月均 / {up.count} 月</th><th>未涨月均 / {down.count} 月</th>
        <th>年度亏损</th><th>胜沪深 300</th><th>胜 {fund}</th><th>最差超额 / 点</th><th>达到 +50 点</th></tr></thead>
      <tbody>{Object.entries(rules).map(([k, label]) => {
        const year = part.annual[k][mode];
        return <tr key={k} data-main={k === 'ADAPT'}><th scope="row">{label}</th>
          {[up, down].map((g, i) => <td key={i} className={tone(g.means[k])}>
            {g.count ? pct(g.means[k]) : '无样本'}</td>)}
          <td>{year.losses} / {year.count}</td><td>{year.wins['000300']}</td><td>{year.wins[fund]}</td>
          <td className={tone(year.worst)}>{signed(year.worst)}</td><td>{year.goals} / {year.count}</td></tr>;
      })}</tbody>
    </table>
    <p>月均使用连续持有的完整自然月。起步方式仅影响右侧年度列。年度窗口有重叠，超额为扣费后收益减同期沪深 300 价格指数收益。</p>
  </>;
}

function Accounts({ part, fund }: Props) {
  const [cost, setCost] = useState('base');
  const [mode, setMode] = useState<StartingMode>('carry');
  const [split, setSplit] = useState(false);
  const old = part.full.BALANCED[cost].net;
  return <>
    <section className="lh-panel lh-q-table lh-part-table">
      <header><h4>全期独立账户 · {scenarios[cost]}</h4><div className="lh-mode">
        {Object.entries(scenarios).map(([k, title]) =>
          <button type="button" key={k} aria-pressed={k === cost} onClick={() => setCost(k)}>{title}</button>)}
      </div></header>
      <table aria-label="换股与仓位的六组独立回测">
        <thead><tr><th>规则</th><th>净收益</th><th>比原组 / 点</th><th>最大回撤</th>
          <th>平均仓位</th><th>累计成本 / 本金</th><th>成交 / 笔</th><th>待核计数</th></tr></thead>
        <tbody>{Object.entries(rules).map(([k, label]) => {
          const v = part.full[k][cost];
          return <tr key={k} data-main={k === 'ADAPT'}><th scope="row">{label}</th>
            <td className={tone(v.net)}>{pct(v.net)}</td>
            <td className={tone(v.net - old)}>{k === 'BALANCED' ? '原组' : signed(v.net - old)}</td>
            <td className={tone(v.drawdown)}>{pct(v.drawdown)}</td><td>{ratio(v.exposure)}</td>
            <td>{ratio(v.costRate)}</td><td>{v.fills.toLocaleString('zh-CN')}</td>
            <td className={v.pending ? 'lh-warn' : undefined}>{v.pending}</td></tr>;
        })}</tbody>
      </table>
      <p>标准账 25 万元，次日开盘。双倍摩擦只翻倍佣金和滑点，延后一天按第二个交易日开盘。待核计数包括长期缺价持仓日、期末缺价和权益事件，保留首版记录。</p>
    </section>
    <section className="lh-panel lh-q-table lh-part-table">
      <header><h4>标准成本</h4>
        <div className="lh-mode">
          <button type="button" aria-pressed={!split} onClick={() => setSplit(false)}>涨跌月与滚动一年</button>
          <button type="button" aria-pressed={split} onClick={() => setSplit(true)}>换股与减仓拆分</button>
        </div>
        {split ? <span>连续持仓 · 完整月的月均净收益差 / 百分点</span> : <div className="lh-mode">
          {(Object.keys(labels) as StartingMode[]).map(k =>
            <button type="button" key={k} aria-pressed={mode === k} onClick={() => setMode(k)}>{labels[k]}</button>)}
        </div>}
      </header>
      {split ? <MonthlyDifferences part={part} /> : <MonthlyOutcomes {...{ part, fund, mode }} />}
    </section>
  </>;
}

function Tests({ data, era }: { data: Participation; era: Era }) {
  const p = data.parts[era];
  const { notices } = data;
  const failed = Object.keys(conditions).filter(k => !p.gates[k]);
  const tests = eras.flatMap(k => Object.values(data.parts[k].tests));
  const significant = tests.filter(t => t.adjusted !== null && t.adjusted < .05).length;
  return <>
    <section className="lh-panel lh-q-table lh-part-table">
      <header><h4>换股减仓相对各组的月均收益差 / 百分点</h4>
        <span>三段统一 Holm 校正后显著 {significant} / {tests.length} 项</span></header>
      <table aria-label="市场参与的七组配对检验">
        <thead><tr><th>对照组</th><th>完整月</th><th>月均差</th><th>95% 区间</th><th>原始 p</th><th>校正 p</th></tr></thead>
        <tbody>{Object.entries(p.tests).map(([k, t]) => <tr key={k} data-main={k === 'BALANCED'}>
          <th scope="row">{rules[k] ?? k}</th><td>{t.months}</td>
          <td className={tone(t.mean)}>{signed(t.mean, 3)}</td>
          <td>{signed(t.lower, 3)} 至 {signed(t.upper, 3)}</td>
          <td>{t.p?.toFixed(4) ?? '序列无变化'}</td><td>{t.adjusted?.toFixed(4) ?? '无法判断'}</td>
        </tr>)}</tbody>
      </table>
      <p>配对重采样 10,000 次，每块 3 个月，双侧检验。区间逐项计算，显著性使用 21 项统一校正后的 p &lt; 0.05。该历史已用于提出假设。</p>
    </section>
    <div className="lh-participation-pair">
      <section className="lh-panel">
        <header><h4>本段未通过的条件</h4><span>{failed.length} / {Object.keys(conditions).length}</span></header>
        <p className="lh-gate-list">{failed.map(k => <span key={k}>{conditions[k]}</span>)}{!failed.length && '本段全部通过'}</p>
        <p>领先须同时超过原组、510300 和 {periods[era].fund}。多数起点要求相对三项参照分别胜过半数年度。三段全部达到要求才进入新数据研究。</p>
        {(['strong', 'weak'] as const).map((k, i) => {
          const { days, beta } = p.exposure[k];
          return <p key={k}>{i ? '偏弱' : '偏强'}后 {days} 个交易日，实际日收益 β
            {beta.ADAPT === undefined ? ' 缺少可估算波动' : ' 原组 ' + beta.BALANCED.toFixed(2) + '，换股减仓 ' + beta.ADAPT.toFixed(2)}</p>;
        })}
      </section>
      <section className="lh-panel">
        <header><h4>原始账本与公告复核</h4><code>{data.digest.slice(0, 12)}</code></header>
        <p>本段 {p.checks.accounts.toLocaleString('zh-CN')} 本账，{p.checks.controls} 本原组逐笔一致。
          换股减仓有 {p.risk.ADAPT.pending} 本带待核标记，长缺价 {p.risk.ADAPT.longGaps} 个持仓日。</p>
        <p>三段合计 {Object.values(notices.rights).reduce((a, b) => a + b, 0)} 条未认购配股保留损失。
          靖远煤电停牌派现涉及 {notices.affected} 本始终按 β 选股的账，{notices.ordersChanged} 本后续交易有变化。</p>
        <p>近段该对照标准账补记应收 {money(notices.full.credited)} 元，收益从 {pct(notices.full.before.net, 3)}
          变为 {pct(notices.full.after.net, 3)}。上方比较均保留首版。</p>
      </section>
    </div>
  </>;
}

export function ParticipationStudy({ data, era, report }: { data: Participation; era: Era; report: IncomeReport }) {
  const [view, setView] = useState<View>('months');
  const risk = useMemo(() => !data.annualRiskError && data.annualRisk && validAnnualRisk(data, report, data.annualRisk)
    ? data.annualRisk : undefined, [data, report]);
  const part = data.parts[era];
  const { fund, start, end } = periods[era];
  const passed = eras.filter(k => Object.values(data.parts[k].gates).every(Boolean)).length;
  return <>
    <section className="lh-panel lh-part-header">
      <div className="lh-picker">
        <h4>换股与减仓 · 历史研究</h4>
        <nav aria-label="行情参与分析">{(Object.keys(overview) as View[]).map(k =>
          <button key={k} type="button" aria-pressed={view === k} onClick={() => setView(k)}>{overview[k]}</button>)}</nav>
        <strong className="lh-warn">通过 {passed} / 3 段 · 未接入模拟</strong>
      </div>
      <p>月末沪深 300 近 60 日不跌，按个股对市场的敏感度 β 接近 1 的程度替换防御排名，目标仓位 95%。下跌则沿用三项等权，目标减至 47.5%。固定中档为 71.25%。</p>
    </section>
    {view === 'months' && <ParticipationMonths key={era} {...{ part, fund, start, end }} />}
    {view === 'accounts' && <Accounts {...{ part, fund }} />}
    {view === 'risk' && (risk ? <ParticipationRisk {...{ data, risk, era, report }} /> :
      data.annualRiskError || data.annualRisk
        ? <p role="alert">年度收益与回撤核对失败，其余行情参与研究保留。</p>
        : <p role="status">该快照尚未附上年度风险核对。</p>)}
    {view === 'sensitivity' && <ParticipationSensitivity key={era} months={part.months} fund={fund} />}
    {view === 'evidence' && <Tests {...{ data, era }} />}
  </>;
}
