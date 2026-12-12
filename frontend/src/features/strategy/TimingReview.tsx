import { useState } from 'react';
import { SignalRow, percent, returns, sign, type Signal } from './PositionSignal';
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

export type TimingTrace = {
  rule: string;
  label: string;
  series?: number[];
  signals?: Partial<Record<string, Signal[]>>;
};

type ClosingPosition = { count: number; largest: number; code?: string; name?: string | null };
export type PositionHistory = Partial<Record<string, Record<string, ClosingPosition | null>>>;

function PositionLine({ label, book }: { label: string; book?: ClosingPosition | null }) {
  return <div className="vc-exposure">
    <span>{label}</span>
    {book ? <>
      <b>{book.count} 只</b>
      <i aria-hidden="true"><i style={{ width: percent(Math.min(1, book.largest)) }} /></i>
      <span title={book.code}>{book.count ? '最大单股 · ' + (book.name || book.code) : '空仓'}</span>
      <b>{percent(book.largest)}</b>
    </> : <span>缺收盘估值</span>}
  </div>;
}

const regimes = ['偏弱', '弱市反弹', '分化', '偏强', '样本不足'];
const stateOf = (item: TimingDay) => item.rebound ? '弱市反弹' : item.regime ?? '样本不足';
function Reading({ label, value }: { label: string; value?: number | null }) {
  return <div>{label}<b className={sign(value)}>
    {value == null ? '数据不足' : returns(value)}
  </b></div>;
}

const rotationRules = ['ROTATE', 'PERSIST', 'DECAY_ROTATE', 'QUALIFIED'];
const entryRules = ['GROWTH', 'INDUSTRY', 'INFLOW', 'BLEND', 'DURABLE', 'PEER_VALUE', 'FAIR_GROWTH'];
const budgetRules = ['REGIME', 'REGIME_NEW', 'DURABLE_REGIME', 'REENTRY_REGIME', 'CYCLE', 'BUFFER', 'RECOVERY', 'FOCUS'];
const repeatRules = ['REENTRY', 'DURABLE_REENTRY'];
type Reentry = Extract<Signal, { kind: 'REENTER' }>;

function BuybackDays({ entries, index, labels, pick }: {
  entries: { i: number; orders: Reentry[] }[]; index: number; labels: string[]; pick: (i: number) => void;
}) {
  if (!entries.length) {
    return null;
  }
  const filled = (order: Reentry) => (order.shares ?? 0) > 0;
  const all = entries.flatMap(item => item.orders);
  return <div className="vc-buybacks vc-skip" role="group" aria-label="按买回信号日定位">
    <span>买回信号 {all.length} · 成交 {all.filter(filled).length}</span>
    {entries.map(({ i, orders }) => {
      const count = orders.filter(filled).length;
      const status = count ? '成交' + (orders.length > 1 ? ' ' + count + ' 笔' : '') :
        orders.every(o => o.outcome === 'SAMPLE_END') ? '段末' :
          orders.every(o => o.outcome === 'NO_ORDER') ? '无委托' : '未成交';
      return <button type="button" key={i} aria-pressed={index === i} onClick={() => pick(i)}
        title={labels[i] + ' · ' + orders.map(o => o.name ?? o.code).join('、')}>
        {labels[i].slice(5)} {status}
      </button>;
    })}
  </div>;
}

const durationRules = ['EXTEND', 'SHORTEN', 'DURATION'];
const stagedRules = ['STAGED', 'NO_REFILL'];
function noSignal(rule: string, hasSignals: boolean, rebound?: boolean) {
  if (rule === 'WINNER') {
    return hasSignals ? '当日没有符合加仓条件的持仓。' : '本段没有同时满足排名、浮盈和动量条件的可调整持仓。';
  }
  if (repeatRules.includes(rule)) {
    return hasSignals ? '当日无再入场检查或新仓提名。' : '本段未出现清仓后十个交易日内再次入选的目标。';
  }
  if (budgetRules.includes(rule)) {
    return '当日没有可调整的持仓目标。';
  }
  if (rule === 'ORIGINAL') {
    return '原策略作为对照，未加改进规则。';
  }
  if (entryRules.includes(rule)) {
    return hasSignals ? '当日没有因排名提升而新增的目标。' : '本段没有因排名提升而新增的目标。';
  }
  if (durationRules.includes(rule) || rule === 'OPPORTUNITY') {
    return hasSignals ? '当日未触发，可切换信号日查看。' : '本段没有触发' +
      (rule === 'OPPORTUNITY' ? '选股或持有期调整。' : '持有期调整。');
  }
  if (rule === 'TILT') {
    return hasSignals ? '当日无新仓预算调整。' : '本段没有可同时调整预算的新仓组合。';
  }
  if (stagedRules.includes(rule)) {
    return hasSignals ? '当日无新的止盈信号。' : '本段没有触发分批止盈。';
  }
  if (rotationRules.includes(rule)) {
    return hasSignals ? '当日没有符合换仓条件的比较。' : '本段没有同时满足持仓、排名和可交易条件的替换组合。';
  }
  if (['REBOUND', 'FLEX'].includes(rule) && rebound) {
    return '市场反弹，当日没有需要额外放行的新仓。';
  }
  return hasSignals ? '当日未触发，可切换信号日查看。' : '本段无弱市拦截、止盈或暂缓买回信号。';
}

export function TimingReview({ market, current, base, trail, benchmark, counterpart, positions }: {
  market: TimingDay[]; current: TimingTrace; base: TimingTrace; trail?: TimingTrace;
  counterpart?: TimingTrace; benchmark?: number[]; positions?: PositionHistory;
}) {
  const labels = market.map(item => item.day);
  const states = market.map(stateOf);
  const days = labels.flatMap((day, i) => current.signals?.[day]?.length ? [i] : []);
  const rotation = rotationRules.includes(current.rule);
  const budget = budgetRules.includes(current.rule);
  const repeat = repeatRules.includes(current.rule);
  const books = positions?.[current.rule];
  const seats = !!books && ['TWO', 'FOUR', 'ORIGINAL'].includes(current.rule);
  const winner = current.rule === 'WINNER';
  const signalTitle = seats ? '收盘持仓' : winner ? '优势加仓' : budget ? '组合仓位' : repeat ? '二次入场' :
    entryRules.includes(current.rule) ? '新仓排名变动' : durationRules.includes(current.rule)
    ? '持有期调整' : current.rule === 'OPPORTUNITY' ? '选股与持有信号' : rotation ? '持仓与候选' : '规则信号';
  const staged = stagedRules.includes(current.rule);
  const recovery = ['REBOUND', 'FLEX'].includes(current.rule);
  const focus = winner ? 'WINNER' : rotation ? 'ROTATE' : staged ? 'TRIM' : recovery ? 'RELEASE' : current.rule === 'MANAGED' ? 'ROTATE' : 'SIZE';
  const trades = days.filter(i => current.signals?.[labels[i]]?.some(s => s.kind === focus));
  const adjusted = days.filter(i => current.signals?.[labels[i]]?.some(s => s.kind === 'BUDGET' && s.base !== s.target));
  const checked = days.filter(i => current.signals?.[labels[i]]?.some(s => s.kind === 'WAIT' || s.kind === 'REENTER'));
  const entries = days.map(i => ({ i, orders: (current.signals?.[labels[i]] ?? [])
    .filter((s): s is Reentry => s.kind === 'REENTER') })).filter(item => item.orders.length);
  const bought = entries.find(item => item.orders.some(order => (order.shares ?? 0) > 0));
  const firstRebound = recovery ? market.findIndex(item => item.rebound) : -1;
  const firstDifference = rotation ? days.find(i => counterpart?.signals?.[labels[i]]?.some(s => s.kind === 'ROTATE')) : null;
  const filledPick = days.find(i => current.signals?.[labels[i]]?.some(s =>
    (s.kind === 'VALUE_PICK' || s.kind === 'WINNER') && (s.shares ?? 0) > 0));
  const [cursor, pick] = useState(bought?.i ?? filledPick ?? adjusted[0] ?? checked[0] ?? trades[0] ?? firstDifference ??
    (firstRebound >= 0 ? firstRebound : days[0] ?? labels.length - 1));
  const index = Math.min(cursor, labels.length - 1);
  const { day, index1, index5, index20, breadth1, breadth, covered, universe, rebound } = market[index];
  const events = current.signals?.[day] ?? [];
  const buybacks = entries.find(item => item.i === index)?.orders ?? [];
  const otherEvents = events.filter(s => s.kind !== 'REENTER' &&
    !(s.kind === 'DURABLE_PICK' && buybacks.some(b => b.code === s.code)));
  const previous = seats ? (index > 0 ? index - 1 : undefined) : days.filter(i => i < index).pop();
  const next = seats ? (index < labels.length - 1 ? index + 1 : undefined) : days.find(i => i > index);
  const lines: TerminalLine[] = [{ name: current.label, values: current.series ?? [], color: 'var(--st-cyan)', area: true }];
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
  addLine(counterpart, counterpart?.label ?? '', 'var(--st-warn)');
  if (benchmark?.length === labels.length) {
    lines.push({ name: '沪深 300', values: benchmark, color: 'var(--st-indigo)', dashed: true });
  }
  const detailed = (budget && entries.length > 0) || (!!books && !seats);
  return <section className="vc-timing" aria-label="市场与持仓时机" data-detailed={detailed}>
    <TerminalSeries labels={labels} lines={lines} selected={index} onPick={pick} title="累计扣费收益"
      format={returns} height={detailed ? 250 : 166} baseline={0} />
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
        <strong>{signalTitle}</strong>
        <span>{seats ? '实持数量与最大单股占比' : winner ? days.length + ' 日检查 · ' + trades.length + ' 日拟加仓' :
          budget ? days.length + ' 日有目标 · ' + adjusted.length + ' 日调整' :
          repeat ? checked.length + ' 日检查再入场' : rotation ? days.length + ' 日比较 · ' + trades.length + ' 日拟换仓' :
          recovery ? trades.length + ' 日额外放行' : staged ? trades.length + ' 日拟减仓' :
            current.rule === 'TILT' ? trades.length + ' 日调整' : days.length + ' 个触发日'}
          {index === market.length - 1 && ' · 区间末日'}</span>
        <div className="vc-skip">
          <button type="button" disabled={previous == null} onClick={() => pick(previous!)}>‹ 上一{seats ? '交易日' : '信号日'}</button>
          <button type="button" disabled={next == null} onClick={() => pick(next!)}>下一{seats ? '交易日' : '信号日'} ›</button>
        </div>
      </div>
      {books && <div className="vc-books" role="group" aria-label="收盘实持与最大单股占权益比例">
        <PositionLine label={current === base ? '原版' : '所选'} book={books[day]} />
        {current !== base && <PositionLine label="原版" book={positions?.[base.rule]?.[day]} />}
      </div>}
      <BuybackDays entries={entries} index={index} labels={labels} pick={pick} />
      {!seats && <div className="vc-events" key={day}>
        {buybacks.map(signal => <SignalRow key={signal.code} signal={signal}
          promotion={events.find(s => s.kind === 'DURABLE_PICK' && s.code === signal.code)} />)}
        {otherEvents.map(signal => <SignalRow key={signal.code + signal.kind} signal={signal} last={index === market.length - 1}
          reference={trail?.signals?.[day]?.find(item => item.code === signal.code)} />)}
        {!events.length && <span className="vc-muted">{noSignal(current.rule, days.length > 0, rebound)}</span>}
      </div>}
    </div>
  </section>;
}
