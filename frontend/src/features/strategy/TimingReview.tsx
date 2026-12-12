import { useState } from 'react';
import { TerminalSeries, type TerminalLine } from './TerminalSeries';

export type TimingDay = {
  day: string;
  regime?: '偏强' | '偏弱' | '分化' | '样本不足';
  index5?: number | null;
  index20?: number | null;
  breadth?: number | null;
  covered?: number;
  universe?: number;
};

type Signal = {
  code: string;
  name?: string | null;
} & (
  | { kind: 'SKIP' | 'DELAY'; weight: number }
  | { kind: 'DEFER'; retreat: number; stock5: number | null }
  | { kind: 'EXIT'; retreat: number; stock5: number | null; executionDay?: string; shares?: number;
      outcome: 'FILLED' | 'PARTIAL' | 'UNFILLED' | 'SAMPLE_END' | 'NO_ORDER' }
);

export type TimingTrace = {
  rule: string;
  label: string;
  series?: number[];
  signals?: Partial<Record<string, Signal[]>>;
};

const actions = { SKIP: '未企稳', DELAY: '暂缓买回', DEFER: '暂缓止盈', EXIT: '触发止盈' };
const regimes = ['偏弱', '分化', '偏强', '样本不足'];
const returns = (n: number) => (n > 0 ? '+' : '') + (n * 100).toFixed(2) + '%';

function outcome(signal: Extract<Signal, { kind: 'EXIT' }>) {
  if (signal.outcome === 'SAMPLE_END') {
    return '段末无次日行情';
  }
  if (signal.outcome === 'NO_ORDER') {
    return '次日无卖单';
  }
  const filled = signal.outcome === 'PARTIAL' ? '部分卖出' : '卖出';
  return (signal.executionDay?.slice(5) ?? '次日') + ' ' +
    (signal.outcome === 'UNFILLED' ? '未成交' : filled + ' ' + signal.shares + ' 股');
}

function SignalRow({ signal, reference }: { signal: Signal; reference?: Signal }) {
  return <div className="vc-signal">
    <span data-kind={signal.kind}>{actions[signal.kind]}</span>
    <strong>{signal.name} <small>{signal.code}</small></strong>
    {'weight' in signal ? <span>预留现金 {(signal.weight * 100).toFixed(2)}%</span> :
      <span>距峰值 {returns(-signal.retreat)} · 5 日 {signal.stock5 == null ? '数据不足' : returns(signal.stock5)}</span>}
    {signal.kind === 'EXIT' && <b>{outcome(signal)}</b>}
    {signal.kind === 'DEFER' && reference?.kind === 'EXIT' && <b>移动止盈组 {outcome(reference)}</b>}
  </div>;
}

function Reading({ label, value }: { label: string; value?: number | null }) {
  return <div>{label}<b className={value && value > 0 ? 'positive' : value && value < 0 ? 'negative' : undefined}>
    {value == null ? '数据不足' : returns(value)}
  </b></div>;
}

export function TimingReview({ market, current, base, trail, benchmark }: {
  market: TimingDay[]; current: TimingTrace; base: TimingTrace; trail?: TimingTrace; benchmark?: number[];
}) {
  const labels = market.map(item => item.day);
  const days = labels.flatMap((day, i) => current.signals?.[day]?.length ? [i] : []);
  const [cursor, pick] = useState(days[0] ?? labels.length - 1);
  const index = Math.min(cursor, labels.length - 1);
  const { day, index5, index20, breadth, covered, universe, regime = '样本不足' } = market[index];
  const events = current.signals?.[day] ?? [];
  const previous = days.filter(i => i < index).pop();
  const next = days.find(i => i > index);
  const lines: TerminalLine[] = [{ name: current.label, values: current.series ?? [], color: 'var(--st-cyan)', area: true }];
  const sameAsBase = current !== base && base.series?.length === labels.length
    && base.series.every((value, i) => value === current.series?.[i]);
  if (sameAsBase) {
    lines[0].name += '（同原版）';
  } else if (current !== base && base.series?.length) {
    lines.push({ name: '原版', values: base.series, color: 'var(--st-ink-soft)', dashed: true });
  }
  if (trail?.series?.length && ['CONFIRM', 'ADAPTIVE', 'DELAY'].includes(current.rule)) {
    lines.push({ name: trail.label, values: trail.series, color: 'var(--st-warn)' });
  }
  if (benchmark?.length) {
    lines.push({ name: '沪深 300', values: benchmark, color: 'var(--st-indigo)', dashed: true });
  }
  return <section className="vc-timing" aria-label="市场与持仓时机">
    <TerminalSeries labels={labels} lines={lines} selected={index} onPick={pick} title="累计扣费收益"
      format={returns} height={152} baseline={0} />
    <div className="vc-context">
      <div className="vc-context-title">
        <strong>收盘环境</strong>
        <time>{day}</time>
        <b data-regime={regime}>{regime}</b>
        <div className="vc-regimes">
          {regimes.map(key => {
            const count = market.filter(item => (item.regime ?? '样本不足') === key).length;
            return count > 0 && <span key={key} data-regime={key}>{key} {count} 日</span>;
          })}
        </div>
      </div>
      <div className="vc-strip" role="group" aria-label="逐日市场环境，白色下划线标出信号日">
        {market.map((item, i) => {
          const label = item.day + ' · ' + (item.regime ?? '样本不足') + (days.includes(i) ? ' · 有信号' : '');
          return <button key={item.day} type="button" aria-label={label} title={label} aria-pressed={i === index}
            tabIndex={-1} data-regime={item.regime} data-signal={days.includes(i)} onClick={() => pick(i)} />;
        })}
      </div>
      <div className="vc-readings">
        <Reading label="沪深 300 · 5 日" value={index5} />
        <Reading label="沪深 300 · 20 日" value={index20} />
        <div>20 日上涨占比<b>{breadth == null ? '样本不足' : (breadth * 100).toFixed(1) + '%'}</b></div>
        <div title="非 ST 股票中至少 100 只有效，覆盖当日名单至少一半">有效 / 名单（只）
          <b>{covered == null ? '缺少截面' : covered + ' / ' + universe}</b></div>
      </div>
      <div className="vc-context-title">
        <strong>规则信号</strong>
        <span>{days.length} 个触发日{index === market.length - 1 && ' · 区间末日'}</span>
        <div className="vc-skip">
          <button type="button" disabled={previous == null} onClick={() => pick(previous!)}>‹ 上一信号日</button>
          <button type="button" disabled={next == null} onClick={() => pick(next!)}>下一信号日 ›</button>
        </div>
      </div>
      <div className="vc-events">
        {events.map(signal => <SignalRow key={signal.code + signal.kind} signal={signal}
          reference={trail?.signals?.[day]?.find(item => item.code === signal.code)} />)}
        {!events.length && <span className="vc-muted">{days.length ? '当日未触发，可切换信号日查看。' :
          '本段无弱市拦截、止盈或暂缓买回信号。'}</span>}
      </div>
    </div>
  </section>;
}
