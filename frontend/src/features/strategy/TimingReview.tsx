import { useState } from 'react';
import { TerminalSeries, type TerminalLine } from './TerminalSeries';

export type TimingDay = {
  day: string;
  regime?: '偏强' | '偏弱' | '分化' | '样本不足';
  index1?: number | null;
  breadth1?: number | null;
  rebound?: boolean;
  index5?: number | null;
  index20?: number | null;
  breadth?: number | null;
  covered?: number;
  universe?: number;
};

type Execution = {
  outcome: 'FILLED' | 'PARTIAL' | 'UNFILLED' | 'SAMPLE_END' | 'NO_ORDER';
  executionDay?: string;
  shares?: number;
};

type Rotation = {
  candidate: string; candidateName?: string | null; rank: number; candidateRank: number;
  stock5: number; candidate5: number; hurdle: number | null;
} & ({ kind: 'KEEP' } | ({ kind: 'ROTATE'; purchase: Execution } & Execution));

type Signal = {
  code: string;
  name?: string | null;
} & (
  | Rotation
  | { kind: 'SKIP' | 'DELAY'; weight: number }
  | ({ kind: 'RELEASE'; weight: number } & Execution)
  | ({ retreat: number; stock5: number | null; limit?: number; volatility20?: number | null }
    & ({ kind: 'DEFER' } | ({ kind: 'EXIT' } & Execution)))
);

export type TimingTrace = {
  rule: string;
  label: string;
  series?: number[];
  signals?: Partial<Record<string, Signal[]>>;
};

const actions = { SKIP: '未企稳', RELEASE: '反弹放行', DELAY: '暂缓买回', DEFER: '暂缓止盈', EXIT: '触发止盈' };
const regimes = ['偏弱', '弱市反弹', '分化', '偏强', '样本不足'];
const stateOf = (item: TimingDay) => item.rebound ? '弱市反弹' : item.regime ?? '样本不足';
const percent = (n: number, digits = 2) => (n * 100).toFixed(digits) + '%';
const returns = (n: number) => (n > 0 ? '+' : '') + percent(n);

const sign = (n?: number | null) => n && n > 0 ? 'positive' : n && n < 0 ? 'negative' : undefined;

function outcome(signal: Execution, side: '买入' | '卖出' = '卖出') {
  if (signal.outcome === 'SAMPLE_END') {
    return '段末无次日行情';
  }
  if (signal.outcome === 'NO_ORDER') {
    return side === '卖出' ? '次日无卖单' : '次日无买单';
  }
  const filled = signal.outcome === 'PARTIAL' ? '部分' + side : side;
  return (signal.executionDay?.slice(5) ?? '次日') + ' ' +
    (signal.outcome === 'UNFILLED' ? side + '未成交' : filled + ' ' + signal.shares + ' 股');
}

function RotationRow({ signal }: { signal: Signal & Rotation }) {
  const gap = signal.candidate5 - signal.stock5;
  const reason = signal.hurdle == null ? '整手预算不足' : signal.candidate5 <= 0 ? '候选近五日未涨' : '领先幅度不足';
  return <div className="vc-rotation">
    <div>
      <span>持仓</span><strong>{signal.name ?? signal.code}</strong>
      <span>第 {signal.rank} 名</span><b className={sign(signal.stock5)}>{returns(signal.stock5)}</b>
      {signal.kind === 'ROTATE' && <em>{outcome(signal)}</em>}
    </div>
    <div>
      <span>候选</span><strong>{signal.candidateName ?? signal.candidate}</strong>
      <span>第 {signal.candidateRank} 名</span><b className={sign(signal.candidate5)}>{returns(signal.candidate5)}</b>
      {signal.kind === 'ROTATE' && <em>{outcome(signal.purchase, '买入')}</em>}
    </div>
    <div>
      <strong>{signal.kind === 'ROTATE' ? '换仓' : '保留 · ' + reason}</strong>
      <span>5 日差 {gap > 0 ? '+' : ''}{(gap * 100).toFixed(2)} 个百分点</span>
      {signal.hurdle != null && <span title="按收盘价估算的整手调仓费用含滑点，除以卖出和买入金额的较小值">
        成本门槛 {percent(signal.hurdle)}
      </span>}
    </div>
  </div>;
}

function SignalRow({ signal, reference }: { signal: Signal; reference?: Signal }) {
  if ('candidate' in signal) {
    return <RotationRow signal={signal} />;
  }
  return <div className="vc-signal">
    <span data-kind={signal.kind}>{actions[signal.kind]}</span>
    <strong>{signal.name} <small>{signal.code}</small></strong>
    {'weight' in signal ? <span>{signal.kind === 'RELEASE' ? '目标仓位' : '预留现金'} {percent(signal.weight)}</span> :
      <span>距峰值 {returns(-signal.retreat)} · 5 日 {signal.stock5 == null ? '数据不足' : returns(signal.stock5)}</span>}
    {signal.kind === 'RELEASE' && <em>{outcome(signal, '买入')}</em>}
    {'limit' in signal && signal.limit != null && <div className="vc-stop">
      <span>{signal.volatility20 == null ? '缺波动数据 · 回退' : '锁定日波动 ' + percent(signal.volatility20)}</span>
      <i aria-hidden="true"><i style={{ width: Math.min(100, signal.retreat / signal.limit * 100) + '%' }} /></i>
      <span>回落线 {percent(signal.limit)}</span>
    </div>}
    {signal.kind === 'EXIT' && <b>{outcome(signal)}</b>}
    {signal.kind === 'DEFER' && reference?.kind === 'EXIT' && <b>移动止盈组 {outcome(reference)}</b>}
  </div>;
}

function Reading({ label, value }: { label: string; value?: number | null }) {
  return <div>{label}<b className={sign(value)}>
    {value == null ? '数据不足' : returns(value)}
  </b></div>;
}

function noSignal(rule: string, hasSignals: boolean, rebound?: boolean) {
  if (rule === 'ROTATE') {
    return hasSignals ? '当日没有符合换仓条件的比较。' : '本段没有同时满足持仓、排名和可交易条件的替换组合。';
  }
  if (['REBOUND', 'FLEX'].includes(rule) && rebound) {
    return '市场反弹，当日没有需要额外放行的新仓。';
  }
  return hasSignals ? '当日未触发，可切换信号日查看。' : '本段无弱市拦截、止盈或暂缓买回信号。';
}

export function TimingReview({ market, current, base, trail, weak, benchmark }: {
  market: TimingDay[]; current: TimingTrace; base: TimingTrace; trail?: TimingTrace; weak?: TimingTrace; benchmark?: number[];
}) {
  const labels = market.map(item => item.day);
  const states = market.map(stateOf);
  const days = labels.flatMap((day, i) => current.signals?.[day]?.length ? [i] : []);
  const rotation = current.rule === 'ROTATE';
  const recovery = ['REBOUND', 'FLEX'].includes(current.rule);
  const trades = days.filter(i => current.signals?.[labels[i]]?.some(s => s.kind === (rotation ? 'ROTATE' : 'RELEASE')));
  const firstRebound = recovery ? market.findIndex(item => item.rebound) : -1;
  const [cursor, pick] = useState(trades[0] ?? (firstRebound >= 0 ? firstRebound : days[0] ?? labels.length - 1));
  const index = Math.min(cursor, labels.length - 1);
  const { day, index1, index5, index20, breadth1, breadth, covered, universe, rebound } = market[index];
  const events = current.signals?.[day] ?? [];
  const previous = days.filter(i => i < index).pop();
  const next = days.find(i => i > index);
  const lines: TerminalLine[] = [{ name: current.label, values: current.series ?? [], color: 'var(--st-cyan)', area: true }];
  const reference = recovery ? weak : ['CONFIRM', 'ADAPTIVE', 'DELAY', 'VOL_TRAIL'].includes(current.rule) ? trail : undefined;
  function addLine(row: TimingTrace | undefined, name: string, color: string, dashed = false) {
    if (row === current || row?.series?.length !== labels.length) {
      return;
    }
    const equal = lines.find(line => row.series?.every((v, i) => v === line.values[i]));
    if (equal) {
      equal.name += '（同' + name + '）';
    } else {
      lines.push({ name, values: row.series, color, dashed });
    }
  }
  addLine(base, '原版', 'var(--st-ink-soft)', true);
  addLine(reference, reference?.label ?? '', 'var(--st-warn)');
  if (benchmark?.length === labels.length) {
    lines.push({ name: '沪深 300', values: benchmark, color: 'var(--st-indigo)', dashed: true });
  }
  return <section className="vc-timing" aria-label="市场与持仓时机">
    <TerminalSeries labels={labels} lines={lines} selected={index} onPick={pick} title="累计扣费收益"
      format={returns} height={166} baseline={0} />
    <div className="vc-context">
      <div className="vc-context-title">
        <strong>收盘环境</strong>
        <time>{day}</time>
        <b data-regime={states[index]}>{states[index]}</b>
        <div className="vc-regimes">
          {regimes.map(key => {
            const count = states.filter(state => state === key).length;
            return count > 0 && <span key={key} data-regime={key}>{key} {count} 日</span>;
          })}
        </div>
      </div>
      <div className="vc-strip" role="group" aria-label="逐日市场环境，白色下划线标出信号日">
        {market.map((item, i) => {
          const label = item.day + ' · ' + states[i] + (days.includes(i) ? ' · 有信号' : '');
          return <button key={item.day} type="button" aria-label={label} title={label} aria-pressed={i === index}
            tabIndex={-1} data-regime={states[i]} data-signal={days.includes(i)} onClick={() => pick(i)} />;
        })}
      </div>
      <div className="vc-readings">
        {'index1' in market[index] && <Reading label="沪深 300 · 当日" value={index1} />}
        <Reading label="指数 5 日" value={index5} />
        <Reading label="指数 20 日" value={index20} />
        {'breadth1' in market[index] && <div>当日上涨<b>{breadth1 == null ? '样本不足' : percent(breadth1, 1)}</b></div>}
        <div title="非 ST 股票中至少 100 只有效，覆盖当日名单至少一半">
          20 日上涨<b>{breadth == null ? '样本不足' : percent(breadth, 1)}</b>
        </div>
        <div title="20 日涨跌有效股数 / 当日股票名单总数">有效 / 名单（只）<b>{covered == null ? '缺少截面' : covered + ' / ' + universe}</b></div>
      </div>
      <div className="vc-context-title">
        <strong>{rotation ? '持仓与候选' : '规则信号'}</strong>
        <span>{rotation ? days.length + ' 日比较 · ' + trades.length + ' 日拟换仓' :
          recovery ? trades.length + ' 日额外放行' : days.length + ' 个触发日'}
          {index === market.length - 1 && ' · 区间末日'}</span>
        <div className="vc-skip">
          <button type="button" disabled={previous == null} onClick={() => pick(previous!)}>‹ 上一信号日</button>
          <button type="button" disabled={next == null} onClick={() => pick(next!)}>下一信号日 ›</button>
        </div>
      </div>
      <div className="vc-events">
        {events.map(signal => <SignalRow key={signal.code + signal.kind} signal={signal}
          reference={trail?.signals?.[day]?.find(item => item.code === signal.code)} />)}
        {!events.length && <span className="vc-muted">{noSignal(current.rule, days.length > 0, rebound)}</span>}
      </div>
    </div>
  </section>;
}
