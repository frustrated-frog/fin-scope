import { useState } from 'react';
import { MinuteExecutionDetails, WindowEvidence, type DetailView } from './MinuteExecutionDetails';
import { gapClockNote, interruptionRanges, windowCounts } from './minuteInterruptions';
import { isOrderScope, orderSelection } from './minuteOrderTrace';
import {
  checkTimeline, count, origins, ratio, sessionText, stamp, time, timingText, tradingPeriods, verdict,
  type CheckTiming, type ExecutionReport, type ExecutionStatus,
} from './minuteExecutionReport';

const interruptionNames = { NO_POLL: '无行情轮询', MISSED: '缺单独检查', CATCH_UP: '补验' };

function Interruptions({ report, book, checks, timing, select }: {
  report: ExecutionReport; book: number; checks: ExecutionStatus['checks'];
  timing: Map<string, CheckTiming>; select: (at: string) => void;
}) {
  const ranges = interruptionRanges(report.windows, book, timing);
  if (!ranges.length) {
    return null;
  }
  return (
    <div className="me-interruptions" role="group" aria-label="轮询和验收缺口">
      <strong className="me-interruptions-title">
        <i aria-hidden="true" />
        定位缺口
      </strong>
      <div className="me-interruption-chips">
        {ranges.map(({ kind, first, last, slots, missing }) => {
          const saved = kind === 'CATCH_UP' && checks.find((c) => c.through === first)?.firstCheckedAt;
          return (
            <button
              type="button"
              key={kind + first}
              className={`me-gap-chip is-${kind.toLowerCase()}`}
              title={`定位至 ${first} 收线明细`}
              onClick={() => select(first)}
            >
              <b>{interruptionNames[kind]}</b> {first}
              {first !== last && `–${last}`}
              {slots > 1 && ` · ${slots} 个时点`}
              {kind === 'NO_POLL' && ` · 缺账 ${count(missing)} 次`}
              {saved && ` · ${slots > 1 ? '首笔 ' : ''}${saved.startsWith(`${report.day}T`) ? time(saved) : stamp(saved)} 记录`}
            </button>
          );
        })}
      </div>
    </div>
  );
}

function level(value: number, base: number) {
  if (!base) {
    return 'none';
  }
  return value === base ? 'met' : value ? 'some' : 'empty';
}

function pctWidth(num: number, den: number) {
  if (!den || den <= 0) {
    return 0;
  }
  return Math.max(0, Math.min(100, (num / den) * 100));
}

const checkLevels = { ON_TIME: 'met', CATCH_UP: 'some', MISSED: 'empty', HISTORY: 'none' };

function Tracks({ report, book, active, select, issues, timing, fixed }: {
  report: ExecutionReport; book: number; active: string; select: (at: string) => void; issues: Set<string | null>;
  timing: Map<string, CheckTiming>; fixed: boolean;
}) {
  const byTime = new Map(report.windows.map((s) => [s.at, s]));
  const live = timing.get(report.through) !== 'HISTORY';
  return (
    <div className="me-tracks-wrap">
      <div className="me-session-headers" aria-hidden="true">
        <span />
        <div className="me-session-label">
          <b>上午场</b>
          <small>09:35 – 11:30 · 24 窗</small>
        </div>
        <div className="me-session-label">
          <b>下午场</b>
          <small>13:05 – 15:00 · 24 窗</small>
        </div>
      </div>

      <div className="me-tracks" data-live={live}>
        <div className="me-track-key">
          <span>收线</span>
          <span>到期入账</span>
          <span>行情取齐</span>
          <span>输入归档</span>
          {live && <span>按时检查</span>}
        </div>
        {tradingPeriods.map((times, period) => (
          <div className="me-period" key={period} role="group" aria-label={period ? '下午收线' : '上午收线'}>
            {times.map((at, index) => {
              const slot = byTime.get(at);
              const tick = index % 6 === 0 || index === 23;
              const axis = <span aria-hidden="true">{tick && at}</span>;
              if (!slot) {
                const hint = fixed ? ' 不在所选检查范围内' : ' 尚无到期报告';
                return (
                  <span key={at} className="me-cell is-future" title={at + hint}>
                    {axis}
                    <i />
                    <i />
                    <i />
                    {live && <i />}
                  </span>
                );
              }
              const qty = windowCounts(slot, book);
              const filled = level(qty.recorded, qty.due);
              const quote = slot.best
                ? level(slot.best.current, slot.best.requested)
                : slot.polls || !slot.due.length
                  ? 'none'
                  : 'absent';
              const input = level(qty.archived, qty.points);
              const timingAt = timing.get(at);
              const summary = [
                at,
                qty.due ? `入账 ${ratio(qty.recorded, qty.due)}` : '无到期账户',
                slot.best ? `最高当期覆盖 ${ratio(slot.best.current, slot.best.requested)}` : slot.polls ? '覆盖缺证' : '无轮询记录',
                qty.points ? `输入归档 ${ratio(qty.archived, qty.points)}` : '无入账',
                timingAt && timingText[timingAt],
                issues.has(at) ? '需复核' : ''
              ]
                .filter(Boolean)
                .join(' · ');
              return (
                <button
                  type="button"
                  className="me-cell"
                  key={at}
                  aria-label={summary}
                  title={summary}
                  aria-pressed={active === at}
                  data-problem={issues.has(at)}
                  onClick={() => select(at)}
                  onKeyDown={(event) => {
                    if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
                      event.preventDefault();
                      const offset = event.key === 'ArrowLeft' ? -1 : 1;
                      const buttons = event.currentTarget.closest('.me-tracks')?.querySelectorAll<HTMLButtonElement>('button');
                      const next = buttons?.[period * 24 + index + offset];
                      next?.focus();
                      next?.click();
                    }
                  }}
                >
                  {axis}
                  <i data-level={filled} />
                  <i data-level={quote} />
                  <i data-level={input} />
                  {live && timingAt && <i data-level={checkLevels[timingAt]} />}
                </button>
              );
            })}
          </div>
        ))}
      </div>
    </div>
  );
}

function initialValue(key: string) {
  return new URLSearchParams(window.location.search).get(key) ?? '';
}

function sync(book: number, at: string, view: DetailView) {
  const url = new URL(window.location.href);
  for (const [key, value] of [
    ['acceptBook', book ? String(book) : ''],
    ['acceptAt', at],
    ['acceptOrders', isOrderScope(view) ? view : '']
  ]) {
    if (value) {
      url.searchParams.set(key, value);
    } else {
      url.searchParams.delete(key);
    }
  }
  window.history.replaceState(window.history.state, '', url);
}

function useWindowSelection(report: ExecutionReport, state: ExecutionStatus) {
  const [chosen, setChosen] = useState(() => Number(initialValue('acceptBook')));
  const [pinned, pin] = useState(() => initialValue('acceptAt') || initialValue('acceptThrough'));
  const [view, setView] = useState<DetailView>(() => {
    const requested = initialValue('acceptOrders');
    return isOrderScope(requested) ? requested : '异常明细';
  });
  const row = report.accounts.find((a) => a.id === chosen);
  const id = row?.id ?? 0;
  const { timing, gaps } = checkTimeline(state, report);
  const findings = [...gaps, ...report.findings.filter((f) => !id || !f.ids.length || f.ids.includes(id))];
  const issues = new Set(findings.filter((f) => !f.incomplete).map((f) => f.at));
  const problemTimes = report.windows.filter((slot) => issues.has(slot.at));
  const selected = report.windows.find((slot) => slot.at === pinned) ?? problemTimes[0] ?? report.windows[report.windows.length - 1];
  function select(at: string) {
    pin(at);
    sync(id, at, view);
  }
  function filter(book: number) {
    const at = view === 'related' ? selected.at : pinned;
    setChosen(book);
    pin(at);
    sync(book, at, view);
  }
  function change(next: DetailView) {
    const at = next === 'related' ? selected.at : pinned;
    setView(next);
    pin(at);
    sync(id, at, next);
  }
  function jump(forward: boolean) {
    const list = forward ? problemTimes : [...problemTimes].reverse();
    const match = list.find((s) => (forward ? s.at > selected.at : s.at < selected.at));
    if (list.length) {
      select((match ?? list[0]).at);
    }
  }
  return { id, row, timing, gaps, findings, issues, problemTimes, selected, view, select, filter, change, jump };
}

export function MinuteWindows({ report, state, onAccount, selectDay, through, openCheck }: {
  report: ExecutionReport; state: ExecutionStatus; onAccount: (id: number, day: string) => void; selectDay: (day: string) => void;
  through: string; openCheck: (at: string) => void;
}) {
  const { id, row, timing, gaps, findings, issues, problemTimes, selected, view, select, filter, change, jump } =
    useWindowSelection(report, state);
  const orders = orderSelection(report.orders, id, selected.at);
  const last = state.checks[state.checks.length - 1];
  const historical = report.reconstructed || last?.origin === 'HISTORY';
  const times = state.checks.filter((c) => c.origin === 'ON_TIME').length;
  const scope = id ? `#${id}` : `${report.accounts.length} 个账户`;
  const totals = row ?? report.totals;
  const recorded = totals.due - totals.missing;

  const duePct = pctWidth(recorded, totals.due);
  const archivePct = pctWidth(totals.archived, totals.points);
  const pollPct = pctWidth(report.polls.reconciled, report.polls.runs);

  return (
    <>
      <section className="me-block me-console" aria-label="分时执行核对">
        <header className="me-section-head me-console-head">
          <div className="me-console-title-group">
            <strong className="me-session-stamp">
              {report.day} · 09:35–{report.through} {through ? '检查存档' : report.closed ? '收盘' : '盘中'}
            </strong>
            <b className="me-verdict-pill" data-verdict={report.result}>
              全账户 · {historical && report.result === 'VERIFIED' ? '账本核对通过' : verdict[report.result]}
            </b>
            {!historical && (
              <span className={`me-pill ${gaps.length ? 'is-warn' : 'is-ok'}`}>
                按时检查 {ratio(times, report.windows.length)} 个窗口
              </span>
            )}
            {report.reconstructed ? (
              <span className="me-stamp-meta">按账本复核于 {stamp(state.asOf)}</span>
            ) : (
              <span className="me-stamp-meta" title={`最近保存 ${stamp(last.checkedAt)}`}>
                {origins[last.origin]}于 {stamp(last.firstCheckedAt)}
              </span>
            )}
          </div>
          <div className="me-console-actions">
            <select aria-label="验收账户" value={id} onChange={(event) => filter(Number(event.target.value))}>
              <option value={0}>全部 {report.accounts.length} 个账户</option>
              {report.accounts.map((a) => (
                <option key={a.id} value={a.id}>
                  #{a.id} · {a.python ? 'Python' : '规则'} · 缺 {a.missing} 次
                </option>
              ))}
            </select>
            {row && (
              <button type="button" className="me-action-btn is-primary" onClick={() => onAccount(id, report.day)}>
                查看 #{id} 账本
              </button>
            )}
          </div>
        </header>

        {through && (
          <p className="me-note is-pinned">
            此处仅展示截至 {through} 的已存检查，含该次检查的后续修订。任务状态和最近交易日仍显示最新情况，另开的账本与行情可查看全日。
          </p>
        )}
        {historical ? (
          <p className="me-note">
            验收服务启用前的记录，仅作历史复核。{report.reconstructed && '本次按留存证据计算，不写入自动验收记录。'}
            {state.activatedAt && `服务启用于 ${stamp(state.activatedAt)}。`}
          </p>
        ) : (
          <p className="me-note" data-session={report.session}>
            整日验收 · <b className="me-inline-verdict" data-verdict={report.session}>{sessionText(report.session)}</b>
            {' · '}有到期账户 {report.windows.filter((w) => w.due.length).length} / 48 个时点
            {' · '}48 次均按时、有样本且账本核对通过才计全天通过。
          </p>
        )}

        <dl className="me-metrics" aria-label={`${scope}累计结果`}>
          <div className={totals.due > 0 && totals.missing === 0 ? 'is-ok' : totals.missing > 0 ? 'is-warn' : ''}>
            <dt>入账 / 应执行 · 次</dt>
            <dd>{totals.due ? ratio(recorded, totals.due) : '无到期时点'}</dd>
            {totals.due > 0 && (
              <span className="me-kpi-bar" aria-hidden="true">
                <b style={{ width: `${duePct}%` }} />
              </span>
            )}
          </div>
          <div className={totals.missing ? 'is-warn' : 'is-clean'}>
            <dt>缺失 · 次</dt>
            <dd className={totals.missing ? 'me-warn' : ''}>{count(totals.missing)}</dd>
            <span className="me-kpi-bar is-flat" aria-hidden="true">
              <b style={{ width: totals.missing ? '100%' : '0%' }} />
            </span>
          </div>
          <div className={totals.points > 0 && totals.archived === totals.points ? 'is-ok' : ''}>
            <dt>输入归档 / 实记 · 份</dt>
            <dd>{totals.points ? ratio(totals.archived, totals.points) : '无入账'}</dd>
            {totals.points > 0 && (
              <span className="me-kpi-bar" aria-hidden="true">
                <b style={{ width: `${archivePct}%` }} />
              </span>
            )}
          </div>
          <div className={totals.cached ? 'is-warn' : 'is-clean'}>
            <dt>已证实用缓存 · 只次</dt>
            <dd className={totals.cached ? 'me-warn' : ''}>
              {totals.archived && (totals.cached || !totals.unverified) ? count(totals.cached) : '无凭证'}
            </dd>
            <span className="me-kpi-bar is-flat" aria-hidden="true">
              <b style={{ width: totals.cached ? '100%' : '0%' }} />
            </span>
          </div>
          <div className={totals.partial ? 'is-warn' : 'is-clean'}>
            <dt>输入不全 · 次</dt>
            <dd>{totals.archived ? count(totals.partial) : '无凭证'}</dd>
            <span className="me-kpi-bar is-flat" aria-hidden="true">
              <b style={{ width: totals.partial ? '100%' : '0%' }} />
            </span>
          </div>
          <div className={report.polls.runs > 0 && report.polls.reconciled === report.polls.runs ? 'is-ok' : ''}>
            <dt>逐股核实 / 轮询 · 轮</dt>
            <dd>{report.polls.runs ? ratio(report.polls.reconciled, report.polls.runs) : '缺轮询'}</dd>
            {report.polls.runs > 0 && (
              <span className="me-kpi-bar" aria-hidden="true">
                <b style={{ width: `${pollPct}%` }} />
              </span>
            )}
          </div>
        </dl>

        <Interruptions report={report} book={id} checks={state.checks} timing={timing} select={select} />

        <div className="me-legend">
          <div className="me-legend-left">
            <strong>{scope} · 五分钟收线</strong>
            <div className="me-legend-swatches">
              <span><i data-level="met" />齐全</span>
              <span><i data-level="some" />{gaps.length ? '部分 / 补验' : '部分'}</span>
              <span><i data-level="empty" />缺失</span>
              <span><i data-level="none" />无样本</span>
              <span><i className="me-under" />需复核</span>
              <small>行情按全账户单轮最高覆盖显示</small>
            </div>
          </div>
          <div className="me-anomaly-stepper">
            <button type="button" disabled={!problemTimes.length} onClick={() => jump(false)}>上一异常</button>
            <span className={problemTimes.length ? 'is-alert' : ''}>{problemTimes.length} 个异常时点</span>
            <button type="button" disabled={!problemTimes.length} onClick={() => jump(true)}>下一异常</button>
          </div>
        </div>

        <Tracks report={report} book={id} active={selected.at} select={select} issues={issues} timing={timing} fixed={!!through} />

        <WindowEvidence
          report={report}
          selected={selected}
          book={id}
          findings={findings.filter((f) => f.at === selected.at)}
          clockNote={gapClockNote(state, report, selected)}
          openCheck={selected.at === through ? undefined : () => openCheck(selected.at)}
          orders={orders}
          showOrders={() => change('related')}
          check={state.checks.find((c) => c.through === selected.at)}
        />
      </section>

      <MinuteExecutionDetails
        state={state}
        report={report}
        book={id}
        active={selected.at}
        orders={orders}
        view={view}
        change={change}
        findings={findings}
        select={select}
        filter={filter}
        selectDay={selectDay}
      />
    </>
  );
}
