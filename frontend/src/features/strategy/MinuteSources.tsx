import { useEffect, useRef, useState } from 'react';
import { readAlphaReport } from './alphaReportRead';
import {
  AccountDay, CheckHeader, DecisionTimes, PollTimeline, emptyPoint, filterText, matches,
  type CheckFilter, type DayCheck, type PointCheck, type SharedFull,
} from './MinuteAcceptance';
import { accountOutcomes, pollPhases } from './PollEvidence';
import { MinuteLedger } from './MinuteLedger';
import { MinuteDeadlines, type DeadlineAudit } from './MinuteDeadlines';
import './MinuteSources.css';

type Counts = Record<string, number>;
type RouteStats = {
  attempts: number; ok: number; skipped: number; samples: number;
  p50Ms: number | null; p95Ms: number | null; maxMs: number | null;
};
type Feed = {
  tracked: number; requested: number; outcomes: Counts; routes: Record<string, Counts>;
  delayedThrough?: Record<string, string>;
  routeStats?: Record<string, RouteStats>;
  maxStaleSeconds: number | null; maxDurationMs: number | null;
};
type Inputs = {
  expected: number; used: number; primary: number; standby: number;
  cached: number; unusedCached: number; unknown: number;
};
type Round = {
  started: string; phase: string; account: string | null; latest: string | null;
  requested: number | null; received: number | null; current: number | null;
  timedOut: number | null; routes?: Record<string, Counts>; outcomes?: Counts;
  delayedThrough?: Record<string, string>;
};
export type SourceSlot = {
  at: string; polls: number;
  coverage?: { runs: number; received: number; requested: number; current: number } | null;
  batch: { latest: string | null } | null;
  decision: { inputs?: Inputs | null } | null;
  feed?: Feed | null;
  rounds?: Round[];
  checks?: PointCheck[];
  sharedFull?: SharedFull | null;
};
export type SourceAudit = {
  day: string; polls: { runs: number; outsideWindow?: number }; feed?: Feed | null;
  comparison?: { id: number; inputs: Record<string, Inputs | null> } | null;
  slots?: SourceSlot[];
  acceptance?: DayCheck;
  deadlines?: DeadlineAudit;
};
type History = { days: string[]; audit: SourceAudit | null };

const labels: Record<string, string> = {
  OK: '返回目标线', LATE_BAR: '行情滞后', MISSING_TARGET: '缺目标线', EMPTY_DATA: '空响应',
  TIMEOUT: '请求超时', LOCAL_QUEUE_TIMEOUT: '本地排队超时', REQUEST_BUDGET_EXCEEDED: '请求预算耗尽',
  DNS_ERROR: '域名解析失败', CONNECTION_ERROR: '连接失败', CIRCUIT_OPEN: '熔断跳过',
  SCHEMA_DRIFT: '格式或数值异常', BAR_IDENTITY_MISMATCH: '证券或周期错配',
  HTTP_429: '请求被限流', HTTP_4XX: '请求被拒', HTTP_5XX: '上游服务异常',
  FRESH_PRIMARY: '主入口通过', FRESH_FALLBACK: '备用通过', STALE_FALLBACK: '缓存拦截',
  UNAVAILABLE: '无可用行情', UNVERIFIED_SOURCE: '来源未核实', OUTSIDE_WINDOW: '超出接收窗口',
  NO_CLOSED_BAR: '无已收线行情', DUPLICATE_BAR: '时间重复', FETCH_ERROR: '取价异常',
};
const routes: Record<string, string> = { primary: '主入口', standby: '备用入口', other: '其他入口' };
const marks = {
  cached: '已用缓存', missing: '缺决策', partial: '输入不全', blocked: '取价受阻',
  invalid: '输入异常', standby: '备用接替', unknown: '来源不全', pending: '待截止', inactive: '未运行', rest: '其他时点',
};
type Mark = keyof typeof marks;
type Row = SourceSlot & { mark: Mark; other?: Inputs | null };
const number = (n: number) => n.toLocaleString('zh-CN');
const counts = (items: Counts, outcomes = false) => Object.entries(items).filter(([, n]) => n > 0)
  .map(([code, n]) => (outcomes && code === 'TIMEOUT' ? '批次截止未返回' : labels[code] ?? '其他结果') + ' ' + number(n)).join(' · ');
const labelTime = (stamp: string, day: string) => stamp.startsWith(day)
  ? stamp.slice(11, 19) : stamp.slice(0, 16).replace('T', ' ');

const inputLabels: Record<string, string> = {
  ...labels, STALE_FALLBACK: '缓存', REJECTED: '标记已拒绝', MISSING_TIME: '时间证据不全',
  AFTER_SEEN: '取回晚于决策取样', LATE_BAR: '收线时刻不符', MISSING_WINDOW: '缺输入窗口',
  INVALID_WINDOW: '行情窗口数据异常',
};
export const inputLabel = (code: string) => inputLabels[code] ?? '未核实';

function inputReasons(items: Counts) {
  return Object.entries(items).map(([reason, n]) =>
    (reason === 'STALE_FALLBACK' ? '已用缓存' : inputLabel(reason)) + ' ' + n + ' 只').join(' · ');
}

function classify(slot: SourceSlot, other?: Inputs | null): Mark {
  const inputs = [slot.decision?.inputs, other];
  const checks = slot.checks;
  if (inputs.some(x => x?.cached)) {
    return 'cached';
  }
  if (checks?.length ? checks.some(c => c.state === 'MISSING') : !slot.decision) {
    return 'missing';
  }
  if (checks?.some(c => c.mismatch || c.invalid || c.late)) {
    return 'invalid';
  }
  if (checks?.some(c => c.partial) || inputs.some(x => x && (x.used < x.expected || x.unusedCached))) {
    return 'partial';
  }
  if (checks?.some(c => c.state === 'NO_ARCHIVE' || c.unverified)) {
    return 'unknown';
  }
  if (checks?.some(c => c.state === 'PENDING')) {
    return 'pending';
  }
  if (checks?.length && checks.every(c => c.state === 'INACTIVE')) {
    return 'inactive';
  }
  if (slot.feed && slot.feed.requested > (slot.feed.outcomes.FRESH_PRIMARY ?? 0) + (slot.feed.outcomes.FRESH_FALLBACK ?? 0)) {
    return 'blocked';
  }
  if (slot.feed?.outcomes.FRESH_FALLBACK || inputs.some(x => x?.standby)) {
    return 'standby';
  }
  if ((!checks?.length && !slot.decision?.inputs) || other === null || inputs.some(x => x?.unknown)) {
    return 'unknown';
  }
  return 'rest';
}

export function RouteTimings({ stats }: { stats?: Record<string, RouteStats> }) {
  if (!stats || !Object.keys(stats).length) {
    return null;
  }
  const ms = (value: number | null) => value == null ? '—' : number(value);
  return <>
    <table className="mn-durations" aria-label="入口尝试与耗时（毫秒）">
      <thead><tr><th>入口</th><th>返回目标 / 尝试</th><th>跳过</th><th>计时样本</th>
        <th>P50</th><th>P95</th><th>最长</th></tr></thead>
      <tbody>{Object.entries(stats).map(([key, s]) => <tr key={key}>
        <th scope="row">{routes[key] ?? '其他入口'}</th>
        <td>{s.attempts ? number(s.ok) + '/' + number(s.attempts) : '未尝试'}</td><td>{number(s.skipped)}</td>
        <td>{s.samples ? number(s.samples) : '无样本'}</td>
        <td>{ms(s.p50Ms)}</td><td>{ms(s.p95Ms)}</td><td>{ms(s.maxMs)}</td>
      </tr>)}</tbody>
    </table>
    <small>耗时单位为毫秒，含排队。跳过的请求不计时。两个入口均来自腾讯。</small>
  </>;
}

function routeResult(events: Counts, day: string, delayed?: string) {
  return counts(events) + (delayed ? ' · 旧线最晚至 ' + labelTime(delayed, day) : '');
}

function FeedSummary({ feed, polls, day }: { feed?: Feed | null; polls: number; day: string }) {
  if (!feed) {
    return <p className="mn-note">{polls
      ? '未留存入口记录。当期数沿用轮询日志，旧记录只按时间标签统计，无法判断请求失败原因。'
      : '无共同轮询记录，无法核对入口状态。'}</p>;
  }
  return <div className="mn-traces">
    <div>
      <div>留存 {feed.tracked}/{polls} 轮 · {number(feed.requested)} 只次
        {feed.maxStaleSeconds != null && <> · 最旧缓存 {number(feed.maxStaleSeconds)} 秒</>}
        {!feed.routeStats && feed.maxDurationMs != null && <> · 最长耗时 {number(feed.maxDurationMs)} ms</>}
      </div>
      {feed.requested > 0 && <div><b>取价结果</b>{counts(feed.outcomes, true)}</div>}
      {Object.entries(feed.routes).map(([route, events]) =>
        <div key={route}><b>{routes[route] ?? '其他入口'}</b>{routeResult(events, day, feed.delayedThrough?.[route])}</div>)}
    </div>
    <div><RouteTimings stats={feed.routeStats} /></div>
  </div>;
}

function AccountInputs({ id, inputs, check }: { id: number; inputs?: Inputs | null; check?: PointCheck }) {
  return <tr><th scope="row">#{id}</th>
    {inputs ? <>
      <td>{inputs.used}/{inputs.expected}</td><td>{inputs.primary}</td><td>{inputs.standby}</td>
      <td className={inputs.cached ? 'mn-alert' : ''}>{inputs.cached}</td>
      <td>{inputs.unusedCached}</td><td>{inputs.unknown}</td>
    </> : <td colSpan={6}>{inputs === undefined ? emptyPoint(check) : '未留存输入快照'}</td>}
  </tr>;
}

function Finding({ row, day }: { row: Row; day: string }) {
  const rounds = row.rounds ?? [];
  const chosen = rounds.findIndex(r => r.account === 'COMMITTED');
  const batch = rounds[chosen];
  if (!row.checks && row.mark === 'cached') {
    return <p className="mn-finding">归档输入含缓存快照。现行规则即使时间标签吻合也会拦截，历史决策保持原样。</p>;
  }
  if (!row.checks && batch && batch.current != null && batch.requested && batch.current < batch.requested) {
    const full = rounds.slice(chosen + 1).find(r => r.requested === batch.requested && r.current === r.requested);
    return <p className="mn-finding">#1 在 {batch.started.slice(11, 19)} 启动的轮次入账，当期 {batch.current}/{batch.requested} 只。
      {full && <>随后在 {full.started.slice(11, 19)} 启动的轮次达到 {full.current}/{full.requested} 只。</>}
    </p>;
  }
  const stamp = rounds[0]?.latest;
  if (stamp && rounds.every(r => r.current === 0 && r.requested && r.latest === stamp)) {
    return <p className="mn-finding">{rounds.length} 轮均无当期行情，最新标签一直停在 {labelTime(stamp, day)}。</p>;
  }
  return null;
}

function FeedPanel({ row, audit }: { row: Row; audit: SourceAudit }) {
  const [wholeDay, setWholeDay] = useState(false);
  return <>
    <div className="mn-switch">
      <strong>入口记录</strong>
      <button type="button" aria-pressed={!wholeDay} onClick={() => setWholeDay(false)}>{row.at} 时段</button>
      <button type="button" aria-pressed={wholeDay} onClick={() => setWholeDay(true)}>全天</button>
    </div>
    <FeedSummary feed={wholeDay ? audit.feed : row.feed} polls={wholeDay ? audit.polls.runs : row.polls} day={audit.day} />
  </>;
}

function SourceDetail({ row, audit, split }: { row: Row; audit: SourceAudit; split: boolean }) {
  const latest = row.batch?.latest;
  return <div className="mn-detail" aria-label="所选收线的行情核验" role="region">
    <div className="mn-heading">
      <strong>{row.at} · {marks[row.mark]}</strong>
      <span>{latest ? '对账批次最新标签 ' + labelTime(latest, audit.day)
        : row.polls ? '未记录行情标签' : '无轮询记录'}</span>
    </div>
    <table aria-label={row.at + ' 账户决策输入（只）'}>
      <thead><tr><th>账户</th><th>已用 / 应有</th><th>主</th><th>备</th><th>已用缓存</th><th>未用缓存</th><th>来源不明</th></tr></thead>
      <tbody>
        <AccountInputs id={1} inputs={row.decision ? row.decision.inputs ?? null : undefined}
          check={row.checks?.find(c => c.id === 1)} />
        {audit.comparison && <AccountInputs id={audit.comparison.id} inputs={row.other}
          check={row.checks?.find(c => c.id === audit.comparison?.id)} />}
      </tbody>
    </table>
    {row.checks && <DecisionTimes checks={row.checks} shared={row.sharedFull} reasons={inputReasons} />}
    <Finding row={row} day={audit.day} />
    {!split && <FeedPanel row={row} audit={audit} />}
  </div>;
}

function RoundHistory({ row, day }: { row: Row; day: string }) {
  if (!row.rounds?.length) {
    return null;
  }
  return <details className="mn-rounds">
    <summary>{row.at} 逐轮取价 · {row.rounds.length} 轮</summary>
    <div className="mn-table">
      <table aria-label={row.at + ' 逐轮取价'}>
        <thead><tr><th>启动</th><th>收到 / 订阅</th><th>当期</th><th>超时</th><th>最新标签</th>
          <th>#1 账户</th><th>入口与结果</th></tr></thead>
        <tbody>{row.rounds.map(p => <tr key={p.started} className={p.account === 'COMMITTED' ? 'mn-committed' : ''}>
          <th scope="row">{p.started.slice(11, 19)}</th>
          <td>{p.received ?? '—'} / {p.requested ?? '—'}</td><td>{p.current ?? '—'}</td><td>{p.timedOut ?? '—'}</td>
          <td>{p.latest ? labelTime(p.latest, day) : '缺记录'}</td>
          <td>{p.account ? accountOutcomes[p.account] ?? '账户状态未知' : '未记载 · ' + (pollPhases[p.phase] ?? '状态未知')}</td>
          <td>{p.outcomes ? <>
            {counts(p.outcomes, true) || '无订阅'}
            {Object.entries(p.routes ?? {}).map(([route, events]) =>
              <small key={route}>{routes[route] ?? '其他入口'} · {routeResult(events, day, p.delayedThrough?.[route])}</small>)}
          </> : '未留存入口记录'}</td>
        </tr>)}</tbody>
      </table>
    </div>
  </details>;
}

function SessionStrip({ period, rows, active, pick }: {
  period: string; rows: Row[]; active: Row; pick: (row: Row) => void;
}) {
  if (!rows.length) {
    return null;
  }
  return <div className="mn-session" role="group" aria-label={period + '收线'}>
    <div>{period} · {rows[0].at} — {rows[rows.length - 1].at}</div>
    <div className="mn-strip">{rows.map((row, index) => <button type="button" key={row.at}
      className={'mn-cell mn-' + row.mark} aria-pressed={row === active}
      tabIndex={row === active || (!rows.includes(active) && index === 0) ? 0 : -1}
      title={row.at + ' · ' + marks[row.mark]} aria-label={row.at + ' ' + marks[row.mark]}
      onKeyDown={event => {
        if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
          event.preventDefault();
          const next = index + (event.key === 'ArrowRight' ? 1 : -1);
          if (rows[next]) {
            pick(rows[next]);
            event.currentTarget.parentElement?.querySelectorAll('button')[next]?.focus();
          }
        }
      }}
      onClick={() => pick(row)} />)}</div>
  </div>;
}

function SourceBody({ rows, audit }: { rows: Row[]; audit: SourceAudit }) {
  const flagged = rows.filter(row => !['rest', 'inactive', 'pending', 'standby'].includes(row.mark));
  const [selected, select] = useState(() => {
    const at = new URLSearchParams(window.location.search).get('minuteAt');
    return rows.find(row => row.at === at)?.at ?? '';
  });
  const [view, setView] = useState<'all' | 'flagged' | CheckFilter>(() =>
    rows.some(r => r.at === selected && !flagged.includes(r)) ? 'all' : 'flagged');
  const table = useRef<HTMLDivElement>(null);
  const narrowed = typeof view === 'object' ? rows.filter(row => matches(row.checks, view)) : [];
  const filter = typeof view === 'object' && narrowed.length ? view : undefined;
  const filtered = view === 'flagged' && flagged.length > 0;
  const visible = filter ? narrowed : filtered ? flagged : rows;
  const active = visible.find(row => row.at === selected) ?? visible.find(row => row.mark === 'cached')
    ?? (filter ? narrowed[0] : flagged[0]) ?? rows[rows.length - 1];
  const split = Boolean(audit.feed?.routeStats);
  useEffect(() => {
    const element = table.current;
    const row = element?.querySelector<HTMLElement>('[aria-current="true"]');
    if (element && row) {
      const top = row.offsetTop - 32;
      if (top < element.scrollTop || row.offsetTop + row.offsetHeight > element.scrollTop + element.clientHeight) {
        element.scrollTop = Math.max(0, top);
      }
    }
  }, [active.at, view]);
  useEffect(() => {
    const url = new URL(window.location.href);
    if (selected && url.searchParams.get('minuteAt') !== active.at) {
      url.searchParams.set('minuteAt', active.at);
      window.history.replaceState(window.history.state, '', url);
    }
  }, [active.at, selected]);
  const pick = (row: Row) => {
    if (!visible.includes(row)) {
      setView('all');
    }
    select(row.at);
  };
  const choose = (next: CheckFilter) => {
    if (filter && filter.id === next.id && filter.field === next.field) {
      setView('flagged');
      return;
    }
    setView(next);
    select(rows.find(row => matches(row.checks, next))?.at ?? '');
  };
  return <div className="mn-body">
    {audit.acceptance && <AccountDay day={audit.acceptance} filter={filter} choose={choose} />}
    {audit.deadlines && <MinuteDeadlines audit={audit.deadlines} day={audit.day} active={active.at} locate={at => {
      setView('all');
      select(at);
    }} />}
    <div className="mn-sessions">
      <SessionStrip period="早盘" rows={rows.filter(r => r.at < '12:00')} active={active} pick={pick} />
      <SessionStrip period="午盘" rows={rows.filter(r => r.at >= '12:00')} active={active} pick={pick} />
    </div>
    <div className="mn-key">{(Object.keys(marks) as Mark[]).map(key => {
      const size = rows.filter(r => r.mark === key).length;
      return size > 0 && <span key={key}><i className={'mn-' + key} />{marks[key]} {size}</span>;
    })}
      {audit.acceptance && <span className="mn-key-note">每格仅显示一项，同一时点可计入多项核验。</span>}
    </div>
    <div className="mn-grid">
      <div>
        <div className="mn-switch">
          <strong>{filter ? filterText(filter) + ' · ' + narrowed.length + ' 个时点' : '共同轮询'}</strong>
          <button type="button" disabled={!flagged.length} aria-pressed={filtered} onClick={() => setView('flagged')}>需核对 {flagged.length}</button>
          <button type="button" aria-pressed={!filtered && !filter} onClick={() => setView('all')}>全部 {rows.length}</button>
        </div>
        <div className="mn-table" ref={table}>
          <table aria-label="五分钟取价覆盖">
            <thead><tr><th>收线</th><th>轮次</th><th>收到 / 订阅</th><th>当期</th><th>核验</th></tr></thead>
            <tbody>{visible.map(row => {
              const c = row.coverage;
              return <tr key={row.at} aria-current={active === row} onClick={() => pick(row)}>
                <th scope="row"><button type="button" aria-pressed={active === row}>{row.at}</button></th>
                <td>{row.polls}</td><td>{c ? number(c.received) + ' / ' + number(c.requested) : '—'}</td>
                <td>{c ? number(c.current) : '—'}</td><td>{marks[row.mark]}</td>
              </tr>;
            })}</tbody>
          </table>
        </div>
        <PollTimeline day={audit.day} at={active.at} rounds={active.rounds} checks={active.checks} shared={active.sharedFull} />
      </div>
      <SourceDetail key={active.at} row={active} audit={audit} split={split} />
    </div>
    {split && <div className="mn-feed" key={active.at}>
      <FeedPanel row={active} audit={audit} />
    </div>}
    <MinuteLedger key={active.at + '-' + filter?.id} day={audit.day} at={active.at}
      checks={active.checks} preferred={filter?.id} reason={inputLabel} />
    <RoundHistory row={active} day={audit.day} />
    <p className="mn-note">全天 {audit.polls.runs} 轮{audit.polls.outsideWindow ? '，其中 ' + audit.polls.outsideWindow + ' 轮在收线后 3 至 300 秒窗口外' : ''}。
      轮询按股票和轮次累计，一只股票在一轮内可尝试两个入口。账户按实际决策输入统计，单位为只。未用缓存不计入已用数量。
      {active.coverage && active.coverage.runs < active.polls && <>所选时段仅 {active.coverage.runs}/{active.polls} 轮留有完整计数。</>}
    </p>
  </div>;
}

export function MinuteSources({ initial, linked, tick }: { initial?: SourceAudit | null; linked: boolean; tick: number }) {
  const panel = useRef<HTMLElement>(null);
  const [expanded, expand] = useState(linked);
  const [day, selectDay] = useState(() => new URLSearchParams(window.location.search).get('minuteDay') ?? '');
  function syncLink(next: string, open: boolean) {
    const url = new URL(window.location.href);
    if (next !== day) {
      url.searchParams.delete('minuteAt');
    }
    if (next) {
      url.searchParams.set('minuteDay', next);
    } else {
      url.searchParams.delete('minuteDay');
    }
    if (!url.hash || url.hash === '#minute-sources') {
      url.hash = open ? 'minute-sources' : '';
    }
    window.history.replaceState(window.history.state, '', url);
  }
  const [result, setResult] = useState<History & { requested: string; tick: number }>();
  const [failed, fail] = useState(false);
  const [retry, refresh] = useState(0);
  useEffect(() => {
    if (linked) {
      expand(true);
      panel.current?.scrollIntoView?.({ block: 'start' });
    }
  }, [linked]);
  useEffect(() => {
    if (!expanded) {
      return;
    }
    const controller = new AbortController();
    fail(false);
    readAlphaReport<History>({ mode: 'minuteSources', date: day || undefined }, controller.signal).then(report => {
      if (!controller.signal.aborted) {
        if (day && report.audit && report.audit.day !== day) {
          fail(true);
          return;
        }
        setResult({ ...report, requested: day, tick });
      }
    }).catch(() => {
      if (!controller.signal.aborted) {
        fail(true);
      }
    });
    return () => controller.abort();
  }, [expanded, day, tick, retry]);
  const current = result?.requested === day && result.tick === tick;
  const audit = current ? result.audit : !expanded && !day ? initial : undefined;
  const rows = (audit?.slots ?? []).map(slot => {
    const other = audit?.comparison?.inputs[slot.at];
    return { ...slot, other, mark: classify(slot, other) };
  });
  const cached = rows.filter(r => r.mark === 'cached').length;
  const intercepted = audit?.feed?.outcomes.STALE_FALLBACK ?? 0;
  return <article className="mn-sources" ref={panel} id="minute-sources" aria-label="五分钟行情来源核验">
    <header>
      <strong>五分钟行情核验</strong>
      {expanded && <select aria-label="行情核验交易日" value={day} onChange={event => {
        selectDay(event.target.value);
        syncLink(event.target.value, true);
      }}>
        <option value="">最新交易日</option>
        {day && !result?.days.includes(day) && <option value={day}>{day}</option>}
        {result?.days.map(d => <option key={d} value={d}>{d}</option>)}
      </select>}
      {audit && <span>{(!expanded || !day) && audit.day + ' · '}模拟 #1{audit.comparison && ' / #' + audit.comparison.id}</span>}
      {audit?.acceptance && expanded
        ? <CheckHeader day={audit.acceptance} polls={audit.polls.runs} tracked={audit.feed?.tracked ?? 0} />
        : <>
          {rows.length > 0 && <span>#1 决策 {rows.filter(r => r.decision).length}/{rows.length} 个时点</span>}
          {cached > 0 && <span className="mn-alert">曾用缓存 {cached} 个时点</span>}
        </>}
      {intercepted > 0 && <span className="mn-alert">缓存拦截 {number(intercepted)} 只次</span>}
      <a href="?agentView=strategy&quantTab=minuteExecution">最新全账户验收 ↗</a>
      <button type="button" aria-expanded={expanded} onClick={() => {
        expand(!expanded);
        syncLink(day, !expanded);
      }}>{expanded ? '收起核验' : '核对行情来源'}</button>
    </header>
    {expanded && (failed ? <p role="alert">行情核验读取失败。<button type="button" onClick={() => refresh(retry + 1)}>重试</button></p>
      : !current ? <p role="status">正在读取逐轮取价记录…</p>
        : audit && rows.length ? <SourceBody key={audit.day} audit={audit} rows={rows} />
          : <p role="status">所选日期没有五分钟行情核验记录。</p>)}
  </article>;
}
