import { useState } from 'react';

const horizons = { bars6: '第 6 根', bars12: '第 12 根', nextClose: '次日收盘', secondClose: '第二日收盘' };
const factors = { momentum: '价格动量', volumeSurprise: '量能突增', closeLocation: '收盘位置', volatility: '波动率' };
type Horizon = keyof typeof horizons;
type Factor = keyof typeof factors;
type Stats = Record<Factor, number> & {
  top: number; bottom: number; pool: number; gap: number; spread: number; signalGap: number;
  ic: number | null; buyGap: number | null; matchedGap: number | null;
};
type Match = {
  at: string; ready: string; openAt: string; end: string; pool: number;
  members: { code: string; score: number; open: number; close: number; status: string; quantity: number }[];
};
type Sample = {
  outside?: number; missing?: number; frames: number; positiveDays: number; buyFrames: number; buyDays: number;
  icDays: number; average: Stats | null; matches: Match[];
  days: (Stats & { date: string; frames: number; buyFrames: number })[];
};
type Account = {
  net: number; pnl: number; fees: number; beforeFees: number; fills: number; drawdown: number; changedRanks: number;
  changedBuys: number; buyCount: number; bought: string[]; exposure: number; stocks: Record<string, number>;
};
export type SelectionPeriod = {
  first: string; end: string; expected: number; observed: number; entry: number; slots: number;
  terms: { feature: Factor; window: number; weight: number }[];
  coverage: Partial<Record<'partial' | 'noPick' | 'noOpen' | 'closed' | 'eligible', number>>;
  horizons: Record<Horizon, Sample>; accounts: Record<Factor | 'original', Account>;
};

function Value({ n, unit = 'bp' }: { n?: number | null; unit?: 'bp' | 'rate' | 'cash' | 'ic' }) {
  if (n == null) {
    return <span className="mt-null" title="缺少有效截面、分数或收益无差异，或没有匹配买入">—</span>;
  }
  const digits = unit === 'ic' ? 3 : 2;
  const scale = unit === 'bp' ? 10000 : unit === 'rate' ? 100 : 1;
  const value = Number((n * scale).toFixed(digits)) || 0;
  return <span className={value > 0 ? 'positive' : value < 0 ? 'negative' : ''}>
    {value > 0 ? '+' : ''}{value.toFixed(digits)}{unit === 'rate' ? '%' : ''}
  </span>;
}

function SignalTable({ period, selected, pick }: {
  period: SelectionPeriod; selected: Horizon; pick: (value: Horizon) => void;
}) {
  return <div className="mt-table">
    <table aria-label="高低分组选股质量">
      <thead><tr>{['观察终点', '时点 / 日', '高分组', '低分组', '原池等权', '高分−低分', '高分−原池', '领先日', 'Rank IC']
        .map(title => <th key={title}>{title}</th>)}</tr></thead>
      <tbody>{(Object.keys(horizons) as Horizon[]).map(key => {
        const h = period.horizons[key];
        const avg = h.average;
        return <tr key={key} data-active={selected === key}>
          <th scope="row"><button aria-pressed={selected === key} onClick={() => pick(key)}>{horizons[key]}</button></th>
          <td>{h.frames} / {h.days.length}</td>
          <td><Value n={avg?.top} /></td><td><Value n={avg?.bottom} /></td><td><Value n={avg?.pool} /></td>
          <td><Value n={avg?.spread} /></td><td><Value n={avg?.gap} /></td>
          <td>{avg ? h.positiveDays + ' / ' + h.days.length : '—'}</td><td><Value unit="ic" n={avg?.ic} /></td>
        </tr>;
      })}</tbody>
    </table>
  </div>;
}

function BuyComparison({ sample }: { sample: Sample }) {
  const [index, pick] = useState(0);
  const match = sample.matches[index];
  if (!match) {
    return <p role="status">这个区间没有同时满足买入成交、原池行情和终点估值要求的时点。</p>;
  }
  return <>
    <div className="mt-bridge">
      <strong>同批买入 · {sample.buyFrames} 个时点 / {sample.buyDays} 天</strong>
      <span>高分组 − 原池 <Value n={sample.average?.matchedGap} /></span>
      <span>买入股 − 原池 <Value n={sample.average?.buyGap} /> 基点</span>
    </div>
    <div className="mt-meta">
      <select aria-label="买入信号时点" value={index} onChange={event => pick(Number(event.target.value))}>
        {sample.matches.map((m, i) => <option key={m.at} value={i}>{m.at.slice(0, 16).replace('T', ' ')} 信号</option>)}
      </select>
      <span>{match.ready.slice(11, 19)} 可用</span>
      <span>{match.openAt.slice(11, 16)} 开盘 → {match.end} 收盘</span>
      <span>该时点原池 <Value n={match.pool} /> 基点</span>
    </div>
    <div className="mt-table"><table aria-label="同批高分候选与买入结果">
      <thead><tr><th>证券</th><th>得分</th><th>模拟执行</th><th>买入股数</th><th>开盘／元</th><th>终点／元</th><th>相对原池／基点</th></tr></thead>
      <tbody>{match.members.map(m => <tr key={m.code}>
        <td>{m.code}</td><td>{m.score.toFixed(3)}</td><td className={m.quantity > 0 ? 'mt-filled' : ''}>{m.status}</td>
        <td>{m.quantity}</td><td>{m.open.toFixed(2)}</td><td>{m.close.toFixed(2)}</td>
        <td><Value n={m.close / m.open - 1 - match.pool} /></td>
      </tr>)}</tbody>
    </table></div>
    <p>只比较原版有模拟买入的信号时点。买入股按股票等权，统一按开盘价计量，未扣费或滑点。未成交的候选可能无法按该价格买入。</p>
  </>;
}

function DailySignals({ sample }: { sample: Sample }) {
  return <div className="mt-scroll">
    <table aria-label="选股分日结果">
      <thead><tr>{['信号日', '时点', '高分−原池', '高分−低分', 'Rank IC', '买入时点', '同批高分−原池', '买入股−原池']
        .map(title => <th key={title}>{title}</th>)}</tr></thead>
      <tbody>{sample.days.map(d => <tr key={d.date}>
        <td>{d.date}</td><td>{d.frames}</td><td><Value n={d.gap} /></td><td><Value n={d.spread} /></td>
        <td><Value n={d.ic} unit="ic" /></td><td>{d.buyFrames}</td>
        <td><Value n={d.matchedGap} /></td><td><Value n={d.buyGap} /></td>
      </tr>)}</tbody>
    </table>
  </div>;
}

function FactorAccounts({ period, sample }: { period: SelectionPeriod; sample: Sample }) {
  const [selected, choose] = useState<Factor>('volumeSurprise');
  const original = period.accounts.original;
  const factor = period.accounts[selected];
  const names = Array.from(new Set([...Object.keys(original.stocks), ...Object.keys(factor.stocks)]));
  const differences = names.map(code => ({ code, value: (factor.stocks[code] ?? 0) - (original.stocks[code] ?? 0) }))
    .sort((a, b) => Math.abs(b.value) - Math.abs(a.value));
  return <>
    <p>仅从入场排序去掉一项。是否达标、退出条件、两日持有和撮合规则不变。「高分变化」随观察终点切换，模拟账户均按全段连续核算。</p>
    <div className="mt-table"><table aria-label="入场排序单项对照">
      <thead><tr>{['去掉的排序项', '高分变化／基点', '排名变化时点', '买入变化时点', '买入／笔', '均仓', '费用／元', '最大回撤', '全段损益／元']
        .map(title => <th key={title}>{title}</th>)}</tr></thead>
      <tbody>{(['original', ...period.terms.map(t => t.feature)] as (Factor | 'original')[]).map(key => {
        const a = period.accounts[key];
        return <tr key={key} data-active={key === selected}>
          <th scope="row">{key === 'original' ? <span>原版 · 对照</span> :
            <button aria-pressed={selected === key} onClick={() => choose(key)}>{factors[key]}</button>}</th>
          <td>{key === 'original' ? '基准' : <Value n={sample.average?.[key]} />}</td>
          <td>{a.changedRanks}</td><td>{a.changedBuys}</td><td>{a.buyCount}</td><td>{(100 * a.exposure).toFixed(1)}%</td>
          <td>{a.fees.toFixed(2)}</td><td><Value unit="rate" n={-a.drawdown} /></td><td><Value unit="cash" n={a.pnl} /></td>
        </tr>;
      })}</tbody>
    </table></div>
    <div className="mt-bridge">
      <strong>去掉{factors[selected]} − 原版</strong>
      <span>扣费前 <Value unit="cash" n={factor.beforeFees - original.beforeFees} /></span>
      <span>费用节省 <Value unit="cash" n={original.fees - factor.fees} /></span>
      <span>净损益差 <Value unit="cash" n={factor.pnl - original.pnl} /> 元</span>
    </div>
    <div className="mt-meta">
      <strong>逐股净损益差／元</strong>
      {differences.map(row => <span key={row.code}>{row.code} <Value unit="cash" n={row.value} /></span>)}
      {!differences.length && <span>两组均无持仓或成交</span>}
    </div>
  </>;
}

export function MomentumSelection({ period }: { period: SelectionPeriod }) {
  const [key, pick] = useState<Horizon>('secondClose');
  const [tab, change] = useState('买入对照');
  const sample = period.horizons[key];
  const c = period.coverage;
  return <>
    <div className="mt-meta">
      <strong>五分钟快照 {period.observed}/{period.expected}</strong>
      <span>评分不全 {c.partial ?? 0}</span><span>未达标 {c.noPick ?? 0}</span>
      <span>窗口已关 {c.closed ?? 0}</span><span>无完整开盘 {c.noOpen ?? 0}</span>
      <span>可比较 {c.eligible ?? 0} 个时点</span>
    </div>
    <div className="mt-marks"><strong>高分股能否跑赢原池</strong><span>价格表现及差额用基点表示 · 100 基点 = 1 个百分点</span></div>
    <SignalTable period={period} selected={key} pick={pick} />
    <div className="mt-meta">
      <strong>{horizons[key]}</strong>
      <span>超出区间 {sample.outside ?? 0}</span><span>缺终点 {sample.missing ?? 0}</span>
      {sample.average && <><span>有效秩相关 {sample.icDays} 天</span>
        <span>从信号收盘算，高分相对原池 <Value n={sample.average.signalGap} /> 基点</span></>}
    </div>
    <div className="mt-filters" role="group" aria-label="选股复验明细">
      {['买入对照', '分日结果', '排序拆解'].map(name =>
        <button key={name} aria-pressed={tab === name} onClick={() => change(name)}>{name}</button>)}
      <span>原版买入 {period.accounts.original.bought.length} 只 · 最短持有两日</span>
    </div>
    {tab === '排序拆解' ? <FactorAccounts period={period} sample={sample} /> :
      !sample.average ? <p role="status">尚无可核对的完整区间，缺失时点不顺延。</p> :
      tab === '买入对照' ? <BuyComparison key={key} sample={sample} /> : <DailySignals sample={sample} />}
    <div className="mt-notes">
      <p>高分组取前 {period.slots} 名中得分 ≥ {period.entry} 的股票，低分组取相同数量的末位股票。领先日按高分组跑赢原池计算，Rank IC 衡量得分与后续收益的排名相关性。</p>
      <p>发布后首个符合撮合时间的完整五分钟区间开盘起算。第 6、12 根从信号时点数，午休跳过、当日截止。按日内时点平均后等权汇总各日。区间有重叠，日内价格变化不代表可卖收益。</p>
    </div>
  </>;
}
