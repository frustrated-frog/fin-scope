import { useState } from 'react';
import {
  count, dayLabel, origins, ratio, sessionText, stamp, useMinuteExecution, verdict, type ExecutionStatus,
} from './minuteExecutionReport';
import { MinuteWindows } from './MinuteWindows';
import './MinuteExecution.css';

function Health({ state }: { state: ExecutionStatus }) {
  const { failure, expected, status, nextAt } = state;
  const due = expected && expected.day + ' ' + expected.through;
  if (status === 'FAILED' && failure) {
    return <span role="alert">{failure.day} {failure.through} 验收失败 · {failure.type} · 后台将重试</span>;
  }
  if (status === 'OVERDUE') {
    return <span role="alert">验收逾期 · {due} 尚未生成报告，请检查行情服务</span>;
  }
  if (status === 'NOT_STARTED') {
    return <span role="alert">验收任务尚未启动，请检查普通模拟服务</span>;
  }
  if (status === 'NO_CALENDAR') {
    return <span role="alert">交易日历未确认，暂停验收</span>;
  }
  if (status === 'UNREADABLE') {
    return <span role="alert">验收快照无法读取，请核对原始轮询和账本</span>;
  }
  if (status === 'DUE') {
    return <span role="status">等待 {due} 验收结果</span>;
  }
  return <span>下一次 {nextAt ? stamp(nextAt).slice(0, 11) : '待交易日历确认'} · 上海时间</span>;
}

function useReportSelection(compact: boolean) {
  const [{ day, through }, setSelection] = useState(() => {
    const params = new URLSearchParams(compact ? '' : window.location.search);
    return { day: params.get('acceptDay') ?? '', through: params.get('acceptThrough') ?? '' };
  });
  function navigate(next: string, fixed: string, keepFocus: boolean) {
    const url = new URL(window.location.href);
    if (next) {
      url.searchParams.set('acceptDay', next);
    } else {
      url.searchParams.delete('acceptDay');
    }
    if (fixed) {
      url.searchParams.set('acceptThrough', fixed);
      url.searchParams.set('acceptAt', fixed);
    } else {
      url.searchParams.delete('acceptThrough');
    }
    if (!keepFocus) {
      url.searchParams.delete('acceptAt');
      url.searchParams.delete('acceptBook');
      url.searchParams.delete('acceptOrders');
    }
    window.history.replaceState(window.history.state, '', url);
    setSelection({ day: next, through: fixed });
  }
  return { day, through, choose: (next: string) => navigate(next, '', false),
    showCheck: (date: string, at: string) => navigate(date, at, true) };
}

export function MinuteExecution({ compact, open, onAccount }: {
  compact: boolean; open: () => void; onAccount: (id: number, day?: string) => void;
}) {
  const { day, through, choose, showCheck } = useReportSelection(compact);
  const { report: state, failed, refresh } = useMinuteExecution(day, through);
  const current = state?.report;
  const latest = state?.recent[0];
  const last = state?.checks[state.checks.length - 1];
  const health = failed
    ? <span role="alert">读取失败{state ? '，保留 ' + stamp(state.asOf) + ' 读取的旧报告' : ''}</span>
    : state ? <Health state={state} /> : <span role="status">正在读取盘中验收…</span>;
  const reload = <button type="button" onClick={refresh}>{failed ? '重新读取' : '刷新报告'}</button>;
  if (compact) {
    return <aside className="me-watch me-strip" aria-label="普通模拟自动验收">
      <strong>盘中验收</strong>
      {current && last && <><span>{current.day} · {origins[last.origin]}至 {current.through}</span>
        {current.result === 'VERIFIED' && last.origin !== 'HISTORY'
          ? <b data-verdict={current.session}>{sessionText(current.session)}</b>
          : <b data-verdict={current.result}>{verdict[current.result]}</b>}
        {last.origin !== 'HISTORY' && latest && latest.onTime < latest.expected
          && <span className="me-warn">按时检查 {ratio(latest.onTime, latest.expected)} 个窗口</span>}
        <span>到期入账 {ratio(current.totals.due - current.totals.missing, current.totals.due)} 次</span>
        {current.totals.missing > 0 && <span className="me-warn">缺 {count(current.totals.missing)} 次</span>}</>}
      {health}{failed && reload}
      <button type="button" onClick={open}>查看盘中验收</button>
    </aside>;
  }
  return <section className="me-watch" aria-label="普通模拟盘中验收">
    <header className="me-strip">
      <strong>普通模拟 · 盘中验收</strong>
      <select aria-label="自动验收交易日" value={day} onChange={e => choose(e.target.value)}>
        <option value="">跟随最新交易日</option>
        {day && !state?.recent.some(r => r.day === day) && !state?.pastDays?.includes(day)
          && <option value={day}>{day}</option>}
        {state?.recent.map(r => <option key={r.day} value={r.day}>{r.day} · {dayLabel(r)}</option>)}
        {!!state?.pastDays?.length && <optgroup label="启用前 · 只读复核">
          {state.pastDays.map(d => <option key={d} value={d}>{d} · 账本复核</option>)}
        </optgroup>}
      </select>
      {through && <><strong>固定至 {through}</strong>
        <button type="button" onClick={() => showCheck(day, '')}>返回当日最新</button></>}
      {health}
      {day && latest && day !== latest.day && <button type="button" onClick={() => choose('')}>
        最新 {latest.day} · {dayLabel(latest)}</button>}
      {reload}
    </header>
    {current && state && (last || current.reconstructed)
      ? <MinuteWindows key={current.day + through} state={state} report={current} onAccount={onAccount} selectDay={choose}
          through={through} openCheck={at => showCheck(current.day, at)} />
      : state && <p className="me-empty">{through ? day + ' ' + through + ' 没有可用的单独检查记录。'
        : day ? day + ' 没有可用的自动验收报告。' : '等待首个已截止的五分钟窗口。'}
        {day && <button type="button" onClick={() => choose('')}>返回最新交易日</button>}</p>}
  </section>;
}
