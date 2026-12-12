import { useState } from 'react';
import { TimingReview, type PositionHistory, type TimingDay, type TimingTrace } from './TimingReview';
import './VariantComparison.css';

type Phase = 'development' | 'holdout';
type Trial = TimingTrace & {
  description: string; followUp?: boolean; covered?: number;
  net: number | null; maximumDrawdown: number | null; meanExposure: number | null;
  changedDays: number; fills: number; requested: number; fees: number;
  staleMarks: number; unresolvedActionDays: number;
};
type TrialSample = {
  market?: TimingDay[]; benchmarkSeries?: number[];
  positions?: PositionHistory;
  start: string; end: string; days: number; benchmark: number;
  flow: { reported: number; candidates: number; candidateDays?: number }; rows: Trial[];
};
export type VariantStudy = {
  capital: number; asOf: string; created: string; phases: Record<Phase, TrialSample>;
};

const groups: Record<string, string> = {
  PEER_VALUE: '选股', FAIR_GROWTH: '选股', BUFFER: '仓位', RECOVERY: '仓位',
  TWO: '持仓', FOUR: '持仓', WINNER: '加仓', FOCUS: '组合',
  DURABLE: '选股', REENTRY: '入场', REGIME: '仓位', REGIME_NEW: '仓位',
  DURABLE_REENTRY: '组合', DURABLE_REGIME: '组合', REENTRY_REGIME: '组合', CYCLE: '组合',
  GROWTH: '选股', INDUSTRY: '选股', INFLOW: '选股', BLEND: '选股',
  EXTEND: '持有', SHORTEN: '持有', DURATION: '持有', OPPORTUNITY: '组合',
  PERSIST: '换仓', DECAY_ROTATE: '换仓', QUALIFIED: '换仓', STAGED: '止盈', NO_REFILL: '止盈',
  TILT: '仓位', TILT_TRAIL: '组合', MANAGED: '组合',
  REBOUND: '环境', VOL_TRAIL: '退出', ROTATE: '换仓', FLEX: '组合',
  MARKET: '环境', CONFIRM: '退出', DELAY: '退出', ADAPTIVE: '组合',
  ORIGINAL: '基线', CHASE: '入场', STABLE: '入场', PULLBACK: '入场',
  TRAIL: '退出', FADE: '退出', LOSS: '退出', QUALITY: '选股',
};
const comparison: Record<string, string> = {
  FAIR_GROWTH: 'DURABLE', BUFFER: 'REGIME_NEW', RECOVERY: 'BUFFER', FOCUS: 'FAIR_GROWTH',
  TWO: 'FOUR', FOUR: 'TWO',
  REGIME_NEW: 'REGIME', REGIME: 'REGIME_NEW', DURABLE_REENTRY: 'DURABLE', DURABLE_REGIME: 'DURABLE',
  REENTRY_REGIME: 'REGIME', CYCLE: 'DURABLE_REENTRY',
  OPPORTUNITY: 'BLEND', DURATION: 'SHORTEN',
  REBOUND: 'MARKET', FLEX: 'MARKET', CONFIRM: 'TRAIL', ADAPTIVE: 'TRAIL', DELAY: 'TRAIL', VOL_TRAIL: 'TRAIL',
  PERSIST: 'ROTATE', DECAY_ROTATE: 'ROTATE', QUALIFIED: 'ROTATE', STAGED: 'CONFIRM',
  NO_REFILL: 'STAGED', TILT_TRAIL: 'VOL_TRAIL', MANAGED: 'STAGED',
};

const filters = {
  focus: { title: '估值与集中度', defaultRule: 'FOCUS',
    rules: ['ORIGINAL', 'PEER_VALUE', 'DURABLE', 'FAIR_GROWTH', 'REGIME_NEW', 'BUFFER', 'RECOVERY',
      'TWO', 'FOUR', 'WINNER', 'FOCUS'] },
  cycle: { title: '盈利、再入场与仓位', defaultRule: 'CYCLE',
    rules: ['ORIGINAL', 'DURABLE', 'REENTRY', 'REGIME_NEW', 'REGIME',
      'DURABLE_REENTRY', 'DURABLE_REGIME', 'REENTRY_REGIME', 'CYCLE'] },
  quality: { title: '选股与持有', defaultRule: 'GROWTH',
    rules: ['ORIGINAL', 'GROWTH', 'INDUSTRY', 'INFLOW', 'BLEND', 'EXTEND', 'SHORTEN', 'DURATION', 'OPPORTUNITY'] },
  holdings: { title: '持仓管理', defaultRule: 'STAGED',
    rules: ['ORIGINAL', 'CONFIRM', 'STAGED', 'NO_REFILL', 'TILT', 'VOL_TRAIL', 'TILT_TRAIL', 'MANAGED'] },
  rotation: { title: '换仓比较', defaultRule: 'QUALIFIED',
    rules: ['ORIGINAL', 'ROTATE', 'PERSIST', 'DECAY_ROTATE', 'QUALIFIED', 'MANAGED'] },
  adjustments: { title: '反弹与换仓', defaultRule: 'VOL_TRAIL',
    rules: ['ORIGINAL', 'MARKET', 'REBOUND', 'TRAIL', 'VOL_TRAIL', 'ROTATE', 'FLEX'] },
  timing: { title: '择时与退出', defaultRule: 'CONFIRM',
    rules: ['ORIGINAL', 'TRAIL', 'MARKET', 'CONFIRM', 'DELAY', 'ADAPTIVE'] },
};
type Filter = keyof typeof filters | 'all';
const signed = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2, minimumFractionDigits: 2, signDisplay: 'exceptZero' });

const exact = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 4, minimumFractionDigits: 4, signDisplay: 'exceptZero' });

function change(value: number | null, unit: '%' | 'points' | 'CNY' = '%', format = exact) {
  if (value == null) {
    return <span className="vc-muted">缺估值</span>;
  }
  const display = unit === 'CNY' ? signed.format(value) + ' 元' : format.format(value * 100) + (unit === '%' ? '%' : '');
  return <b className={value > 0 ? 'positive' : value < 0 ? 'negative' : undefined}>{display}</b>;
}

function PositionStats({ sample, rule }: { sample: TrialSample; rule: string }) {
  const positions = sample.positions?.[rule];
  const records = (sample.market ?? []).flatMap(({ day }) => {
    const value = positions?.[day];
    return value ? [{ ...value, day }] : [];
  });
  if (!records.length) {
    return <td colSpan={2} className="vc-muted">缺收盘估值</td>;
  }
  const peak = records.reduce((a, b) => b.largest > a.largest ? b : a);
  const mean = records.reduce((sum, item) => sum + item.count, 0) / records.length;
  return <>
    <td title={'含空仓，共 ' + records.length + ' 个有效收盘日'}>{mean.toFixed(2)}</td>
    <td title={peak.count ? peak.day + ' · ' + (peak.name || peak.code) + ' 占账户权益' : '全段空仓'}>
      {(peak.largest * 100).toFixed(1)}%
    </td>
  </>;
}

export function VariantComparison({ study, phase, onPhase, job }: {
  study: VariantStudy; phase: Phase; onPhase: (phase: Phase) => void; job: number;
}) {
  const sample = study.phases[phase];
  const { flow, market } = sample;
  const available = (Object.keys(filters) as (keyof typeof filters)[]).filter(key => market?.length &&
    sample.rows.some(row => row.rule === filters[key].defaultRule));
  const [selected, select] = useState(available.length ? filters[available[0]].defaultRule : 'ORIGINAL');
  const [filter, setFilter] = useState<Filter>(available[0] ?? 'all');
  const group = filter !== 'all' && available.includes(filter) ? filters[filter] : null;
  const rows = group ? group.rules.flatMap(rule => sample.rows.filter(row => row.rule === rule)) : sample.rows;
  const base = rows.find(row => row.rule === 'ORIGINAL');
  if (!base) {
    return null;
  }
  const current = rows.find(row => row.rule === selected) ?? base;
  const missing = (row: Trial) => row.rule === 'QUALITY' && !flow.reported ||
    row.covered === 0 && (row.rule === 'DURABLE' ||
      (!['OPPORTUNITY', 'FOCUS'].includes(row.rule) && !filters.cycle.rules.includes(row.rule)));
  const showPositions = group === filters.focus && !!sample.positions;
  const showPending = !showPositions || rows.some(row => row.unresolvedActionDays || row.staleMarks);
  const columns = ['改动 / 规则', '扣费收益', '较原版 / 百分点', '最大回撤', '平均仓位',
    ...(showPositions ? ['平均实持 / 只', '最高单股'] : []), '目标不同 / 日', '成交 / 委托', '税费 / 元',
    ...(showPending ? ['待核验 / 股日'] : [])];
  const valuation = ['PEER_VALUE', 'FAIR_GROWTH', 'FOCUS'].includes(current.rule);
  const counterpart = rows.find(row => row.rule === comparison[current.rule] && !missing(row));
  const scale = Math.max(.0001, ...rows.map(row => Math.abs(row.net ?? 0)));
  return <section className="vc-panel" aria-label="单项改进对照">
    <div className="vc-bar">
      <h4>单项改进对照 <span>#{job}</span></h4>
      <span>{sample.start} — {sample.end} · {sample.days} 个交易日
        {flow.candidateDays != null && flow.candidateDays < sample.days && ' · 有候选 ' + flow.candidateDays + ' 日'}</span>
      <span>本金 {study.capital.toLocaleString('zh-CN')} 元</span>
      <span>沪深 300 {change(sample.benchmark, '%', signed)}</span>
      {!!available.length && <div className="dr-phase" role="group" aria-label="改进方向">
        {available.map(key => <button key={key} type="button" aria-pressed={group === filters[key]} onClick={() => {
          if (!filters[key].rules.includes(selected)) {
            select(filters[key].defaultRule);
          }
          setFilter(key);
        }}>{filters[key].title}</button>)}
        <button type="button" aria-pressed={!group} onClick={() => setFilter('all')}>全部 {sample.rows.length} 组</button>
      </div>}
      <div className="dr-phase" role="group" aria-label="改进对照区间">
        {(['development', 'holdout'] as const).map(key => <button key={key} type="button"
          aria-pressed={phase === key} onClick={() => onPhase(key)}>{key === 'holdout' ? '留出段' : '开发段'}</button>)}
      </div>
    </div>
    <div className="vc-scroll">
      <table aria-label="单项改进与原策略扣费比较">
        <thead><tr>{columns.map(label => <th scope="col" key={label}>{label}</th>)}</tr></thead>
        <tbody>{rows.map(row => {
          const noData = missing(row);
          const net = row.net;
          const size = Math.abs(net ?? 0) / scale * 50;
          const delta = net != null && base.net != null ? net - base.net : null;
          return <tr key={row.rule} data-group={groups[row.rule]} data-chosen={current.rule === row.rule}
            onClick={() => select(row.rule)}>
            <th scope="row"><button type="button" aria-pressed={current.rule === row.rule} title={row.description}>
              <span>{groups[row.rule]}</span>{row.label}
              {row.followUp && <small className="vc-follow" title="首次复算后追加，使用相同历史区间">追加</small>}
            </button></th>
            {noData ? <td colSpan={columns.length - 1}>{row.rule === 'QUALITY' ?
              '缺少资金流与选股因子的共同样本' : '本段缺少该规则所需的完整因子数据'}</td> : <>
              <td><div className="vc-return">
                <i aria-hidden="true"><i style={{ left: (net && net < 0 ? 50 - size : 50) + '%', width: size + '%',
                  background: net && net < 0 ? 'var(--st-down)' : 'var(--st-up)' }} /></i>
                {change(net)}
              </div></td>
              <td>{row === base ? <span className="vc-muted">原版</span> : change(delta, 'points')}</td>
              <td>{row.maximumDrawdown == null ? '缺估值' : signed.format(-100 * row.maximumDrawdown) + '%'}</td>
              <td>{row.meanExposure == null ? '无估值日' : (100 * row.meanExposure).toFixed(1) + '%'}</td>
              {showPositions && <PositionStats sample={sample} rule={row.rule} />}
              <td>{row === base ? '—' : row.changedDays}</td>
              <td>{row.fills} / {row.requested}</td>
              <td>{row.fees.toFixed(2)}</td>
              {showPending && <td className={row.unresolvedActionDays || row.staleMarks ? 'vc-pending' : 'vc-muted'}>
                {row.unresolvedActionDays}{!!row.staleMarks && ' · 旧估值 ' + row.staleMarks}
              </td>}
            </>}
          </tr>;
        })}</tbody>
      </table>
    </div>
    <div className="vc-description" aria-live="polite"><strong>{current.label}</strong>
      <span>{current.description}{current.followUp && <em> 同区间追加复算。</em>}</span>
      {current !== base && current.net != null && base.net != null && !missing(current) &&
        <span className="vc-cash">
          <span>期末较原版 {change((current.net - base.net) * study.capital, 'CNY')}</span>
          {counterpart?.net != null && counterpart.net !== base.net &&
            <span>较{counterpart.label} {change((current.net - counterpart.net) * study.capital, 'CNY')}</span>}
        </span>}
    </div>
    {!!market?.length && current.series?.length === market.length && !missing(current) &&
      <TimingReview key={phase + current.rule} market={market} current={current} base={base}
        positions={showPositions || !group ? sample.positions : undefined}
        trail={rows.find(row => row.rule === 'TRAIL')} counterpart={counterpart} benchmark={sample.benchmarkSeries} />}
    <footer>
      <span>历史复算 · 次日开盘价近似 · 整手交易 · 现金分红税前 · 未改动模拟账户</span>
      {valuation ? <span>
        {current.rule === 'PEER_VALUE' ? '同行估值' : '盈利与估值'}可比 {current.covered?.toLocaleString('zh-CN') ?? '未知'}
        {' / '}{flow.candidates.toLocaleString('zh-CN')} 股日 · 缺数保留原名次
      </span> : showPositions || ['BUFFER', 'RECOVERY', 'TWO', 'FOUR', 'WINNER'].includes(current.rule) ?
        <span>实际持股数含空仓日 · 最高单股按收盘市值占权益计算 · 缺估值日不计</span>
      : (group === filters.cycle || (current !== base && filters.cycle.rules.includes(current.rule))) ? <span>
        {current.covered != null ? '三季盈利覆盖 ' + current.covered.toLocaleString('zh-CN') + ' / ' +
          flow.candidates.toLocaleString('zh-CN') + ' 股日 · 缺数保留原名次' :
          '按实际清仓日计算再入场间隔 · 目标仓位与成交后仓位可能不同'}
      </span> : groups[current.rule] === '持有' ? <span>按实际持仓成本计算浮盈亏 · 最低持有期逐批检查</span>
        : current.covered != null ? <span>
        {current.covered ? '新仓因子覆盖 ' + current.covered.toLocaleString('zh-CN') + ' / ' +
          flow.candidates.toLocaleString('zh-CN') + ' 股日 · 原排名和因子各占一半，缺项保留原位' :
          current.rule === 'OPPORTUNITY' ? '缺少完整选股因子，仅调整持有期' : '缺少完整选股因子'}
      </span> : <span>综合选股 {flow.reported.toLocaleString('zh-CN')} / {flow.candidates.toLocaleString('zh-CN')} 股日 · 新浪资金流事后补取，滞后一交易日</span>}
    </footer>
  </section>;
}
