import { useState } from 'react';
import { orderText } from './MinuteLedger';
import { MinuteOrders } from './MinuteOrders';
import { isOrderScope, orderIssues, type OrderScope, type OrderSelection } from './minuteOrderTrace';
import { inputLabel, RouteTimings } from './MinuteSources';
import { accountOutcomes } from './PollEvidence';
import {
  count, origins, ratio, sessionText, sourceLink, stamp, time, timingText, verdict, type ExecutionReport, type ExecutionStatus,
  type ExecutionWindow, type Finding,
} from './minuteExecutionReport';

const reasons: Record<string, string> = {
  NO_POLL: '无轮询记录', NO_CURRENT: '未取得当期行情', ...accountOutcomes,
};
const labels: Record<string, string> = {
  ...orderIssues,
  MISSED: timingText.MISSED, CATCH_UP: '未按时检查，已补验',
  NO_POLL: '无轮询记录', FAILED_POLL: '轮询失败', UNFINISHED_POLL: '轮询未结束',
  UNVERIFIED_POLL: '缺逐股回执', OUTSIDE_POLL: '窗口外或未匹配的轮询记录', UNVERIFIED_LATENCY: '入口耗时缺证',
  MISSING: '缺入账', NO_ARCHIVE: '无可读输入', UNVERIFIED_COMMIT: '缺入账时间', TIMING_MISMATCH: '执行时序不符',
  UNVERIFIED_INPUT: '输入缺少来源或时间', PARTIAL: '输入不全', LATE_INPUT: '输入处理超时', INPUT_MISMATCH: '与行情回执不符',
  INVALID_INPUT: '输入异常', STRATEGY_ERROR: '策略运行失败', LEDGER_MISMATCH: '入账记录不匹配',
  UNREADABLE_POINT: '账本点位损坏', ACTION_GAP: '公司行为待核验', MARK_GAP: '账本标记缺行情',
  UNVERIFIED_DEADLINE: '处理时限缺证', EXPIRED: '已过期回滚', LATE_FINISH: '处理结束偏晚',
};

function findingText(row: Finding) {
  const reason = row.reason && (reasons[row.reason] ?? inputLabel(row.reason));
  if (row.code === 'INVALID_INPUT' && row.reason === 'STALE_FALLBACK') {
    return '实际使用缓存';
  }
  return [labels[row.code] ?? '待核对', reason].filter(Boolean).join(' · ');
}

function findingScope(row: Finding, book: number) {
  if (row.checkGap) {
    return '自动验收';
  }
  if (!row.ids.length) {
    return '共享轮询';
  }
  if (book) {
    return `#${book}`;
  }
  return row.ids.length > 4 ? `${row.ids.length} 户` : row.ids.map((id) => `#${id}`).join('、');
}

function findingCount(row: Finding) {
  if (!row.count) {
    return '';
  }
  if (row.symbols) {
    return (row.ids.length > 1 ? '各 ' : '') + count(row.count) + (row.code.startsWith('ORDER_') ? ' 笔' : ' 只');
  }
  return count(row.count) + (row.code === 'UNVERIFIED_POLL' ? ' 轮' : ' 条');
}

function Deadlines({ report, at, book }: { report: ExecutionReport; at: string; book: number }) {
  const rows = report.deadlines.rows.filter((row) => row.at === at && (!book || row.id === book));
  return (
    <>
      {rows.map((row) => (
        <div className="me-deadline" key={row.id + row.started}>
          <b>#{row.id} · {row.outcome === 'WINDOW_EXPIRED' ? '已回滚，未入账' : '处理结束偏晚'}</b>
          <span>轮询 {time(row.started)} · 结束 {time(row.finished)} · 超出 {count(row.overtimeMs)} ms</span>
          {row.outcome === 'WINDOW_EXPIRED' ? (
            <>
              <span>{row.nextAt ? `后续首笔入账 ${time(row.nextAt)}` : '当日尚无后续入账'}</span>
              {row.priorOrders?.map((order, i) => (
                <span key={i}>
                  此前 {order.code} · {order.availableAt && time(order.availableAt)} {orderText({ ...order, action: '信号' })}
                </span>
              ))}
              {!row.priorOrders?.length && <span>当日未找到可追踪的在途信号</span>}
              {!!row.unreadablePoints && <span>另有 {row.unreadablePoints} 个点位缺证</span>}
            </>
          ) : (
            <>
              {!row.signals ? (
                <span>账本事件缺证</span>
              ) : (
                row.signals.map((s, i) => (
                  <span key={i}>
                    {s.code} · {time(s.availableAt)} 晚发{orderText(s)}
                  </span>
                ))
              )}
              {!!row.unverifiedSignals && <span>{row.unverifiedSignals} 条信号时间缺证</span>}
              {row.signals?.length === 0 && !row.unverifiedSignals && <span>未发现晚发信号</span>}
            </>
          )}
        </div>
      ))}
    </>
  );
}

export function WindowEvidence({
  report,
  selected,
  book,
  findings,
  check,
  clockNote,
  orders,
  showOrders,
  openCheck
}: {
  report: ExecutionReport;
  selected: ExecutionWindow;
  book: number;
  findings: Finding[];
  clockNote: string;
  check?: ExecutionStatus['checks'][number];
  orders: OrderSelection;
  showOrders: () => void;
  openCheck?: () => void;
}) {
  const { at, gap, best, sharedFull } = selected;
  const relevant = (ids: number[]) => (book ? ids.filter((id) => id === book).length : ids.length);
  return (
    <div className="me-focus" aria-label={`${at} 收线明细`}>
      <header className="me-focus-head">
        <div className="me-focus-meta">
          <strong className="me-focus-clock">{at}</strong>
          <span className="me-focus-chip">
            {book ? `#${book}` : '全账户'} · 到期 {relevant(selected.due)} 户 · 入账 {relevant(selected.points)} 户 · 有输入 {relevant(selected.archived)} 户
          </span>
        </div>
        <div className="me-focus-actions">
          {orders && (
            <button type="button" className="me-action-btn" onClick={showOrders}>
              关联委托 {orders.related.length} 笔{orders.unreadable > 0 && ' · 部分缺证'}
            </button>
          )}
          {check && check.origin !== 'HISTORY' && openCheck && (
            <button type="button" className="me-action-btn" onClick={openCheck}>
              查看 {at} 检查存档
            </button>
          )}
          <a className="me-action-link" href={sourceLink(report.day, at)}>逐轮行情 ↗</a>
        </div>
      </header>

      <div className="me-focus-facts">
        {(gap || sharedFull) && (
          <div className="me-focus-facts-copy">
            {gap && (
              <p>
                前一轮 {gap.previous ? time(gap.previous) : '无记录'} · 后一轮 {gap.next ? time(gap.next) : '尚无记录'} · {clockNote}
              </p>
            )}
            {sharedFull && (
              <p>
                共享行情首次取齐 {time(sharedFull.at)} · {sharedFull.count} 只
                {sharedFull.verified ? ' · 逐股已核实' : ' · 仅数量取齐，逐股来源缺证'}
              </p>
            )}
          </div>
        )}
        <div className="me-focus-telemetry">
          <span className="me-focus-chip">
            {selected.polls ? `${selected.polls} 轮 · 留存 ${selected.tracked} 轮` : '无轮询记录'}
          </span>
          {best && <span className="me-focus-chip">当期最高 {ratio(best.current, best.requested)} 只</span>}
          {selected.blocked != null && (
            <span className={`me-focus-chip${selected.blocked > 0 ? ' is-warn' : ''}`}>
              拦截缓存 {selected.blocked} 只次
            </span>
          )}
        </div>
      </div>

      <div className="me-flags">
        {findings
          .filter((f) => f.code !== 'NO_POLL')
          .map((f, i) => (
            <span
              key={i}
              className={`me-flag-pill${f.incomplete ? '' : ' me-warn'}`}
              title={f.ids.map((id) => `#${id}`).join('、')}
            >
              {findingScope(f, book)} · {findingText(f)} {findingCount(f)}
              {f.early && ' · 提前使用部分输入'}
              {f.finishedAt && ` · 处理结束 ${time(f.finishedAt)}`}
              {f.firstFullAt && ` · 账户取齐 ${time(f.firstFullAt)}`}
              {f.recovered && ' · 后续轮次恢复'}
            </span>
          ))}
        {!findings.length && (
          <span className="me-flag-pill is-ok">{relevant(selected.points) ? '未发现执行异常' : '无到期样本'}</span>
        )}
        {check ? (
          <span className="me-flag-meta">
            {origins[check.origin]} {stamp(check.firstCheckedAt)}
            {check.firstCheckedAt !== check.checkedAt && ` · 更新 ${stamp(check.checkedAt)}`}
          </span>
        ) : (
          !findings.some((f) => f.checkGap) && <span className="me-flag-meta">启用前 · 仅历史复核</span>
        )}
      </div>
      <Deadlines report={report} at={at} book={book} />
    </div>
  );
}

function Feed({ report }: { report: ExecutionReport }) {
  const { feed, polls } = report;
  return (
    <div className="me-feed-wrap">
      <p className="me-feed-summary">
        全账户共享 · 回执留存 {ratio(polls.tracked, polls.runs)} 轮 · 逐股核对 {count(polls.reconciled)} 轮 · 窗口外 {polls.outsideWindow} 轮
        {' · '}未结束 {polls.unfinished} 轮 · 失败 {polls.failed} 轮
      </p>
      <div className="me-scroll">
        <table aria-label="上下午行情覆盖">
          <thead>
            <tr>
              <th>时段</th>
              <th>有轮询 / 到期</th>
              <th>数量取齐</th>
              <th>逐股已核实</th>
              <th>有计数 / 轮询</th>
              <th>收到 / 请求 · 只次</th>
              <th>当期 / 请求 · 只次</th>
            </tr>
          </thead>
          <tbody>
            {report.coverage.map((p) => (
              <tr key={p.period}>
                <th>{p.period === 'AM' ? '上午' : '下午'}</th>
                <td>{ratio(p.polled, p.slots)}</td>
                <td>{p.full} 个时点</td>
                <td>{!p.measured ? '无样本' : p.full && !p.verifiedFull ? '缺逐股凭证' : `${p.verifiedFull} 个时点`}</td>
                <td>{ratio(p.measured, p.polls)}</td>
                <td>{p.measured ? ratio(p.received, p.requested) : '无样本'}</td>
                <td>{p.measured ? ratio(p.current, p.requested) : '无样本'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {feed ? (
        <div className="me-feed-routes">
          <p>
            已留存的轮次中，主入口通过 {count(feed.outcomes.FRESH_PRIMARY ?? 0)} 只次，备用通过 {count(feed.outcomes.FRESH_FALLBACK ?? 0)} 只次，
            拦截缓存 {count(feed.outcomes.STALE_FALLBACK ?? 0)} 只次。实际使用量以账户归档为准。
          </p>
          <RouteTimings stats={feed.routeStats} />
          {!Object.keys(feed.routeStats ?? {}).length && <p>缺入口计时，无法核对耗时分位数。</p>}
        </div>
      ) : (
        <p>没有可读的入口回执，备用通过、缓存拦截和入口耗时均无法核实。</p>
      )}
    </div>
  );
}

const tabs = ['异常明细', '委托追踪', '逐户核对', '行情入口', '验收记录'] as const;
export type DetailView = Exclude<(typeof tabs)[number], '委托追踪'> | OrderScope;

export function MinuteExecutionDetails({
  state,
  report,
  book,
  active,
  findings,
  select,
  filter,
  selectDay,
  orders,
  view,
  change
}: {
  state: ExecutionStatus;
  report: ExecutionReport;
  book: number;
  active: string;
  findings: Finding[];
  select: (at: string) => void;
  filter: (book: number) => void;
  selectDay: (day: string) => void;
  orders: OrderSelection;
  view: DetailView;
  change: (view: DetailView) => void;
}) {
  const tab = isOrderScope(view) ? '委托追踪' : view;
  const orderTab = isOrderScope(view) ? view : orders?.review.length ? 'review' : 'all';
  const [all, include] = useState(false);
  const alerts = findings.filter((f) => !f.incomplete);
  const visible = all || !alerts.length ? findings : alerts;
  const { deadlines } = report;
  const closed = state.recent.filter((d) => d.through === '15:00' && d.origin !== 'HISTORY');
  const hasDeadlineIssue = deadlines.expired > 0 || deadlines.late > 0 || deadlines.lateSignals > 0;

  return (
    <section className="me-block me-lists" aria-label="验收证据">
      <header className="me-section-head me-evidence-head">
        <nav className="me-tabs" aria-label="验收明细">
          {tabs.map((t) => (
            <button
              type="button"
              key={t}
              aria-pressed={tab === t}
              onClick={() => change(t === '委托追踪' ? orderTab : t)}
            >
              {t}
              {t === '委托追踪' && !!orders?.review.length && (
                <span className="me-warn"> · {orders.review.length} 笔待核</span>
              )}
            </button>
          ))}
        </nav>

        <div className="me-evidence-meta">
          <span className={`me-deadline-summary${hasDeadlineIssue ? ' is-warn' : ''}`}>
            全账户 · 处理超时回滚 {deadlines.expired} 次 · 结束偏晚 {deadlines.late} 次 · 确认晚发 {deadlines.lateSignals} 条
            {deadlines.unverifiedSignalRows > 0 && ` · 另有 ${deadlines.unverifiedSignalRows} 次缺信号凭证`}
          </span>
          {tab === '异常明细' && alerts.length > 0 && alerts.length < findings.length && (
            <label className="me-check-toggle">
              <input type="checkbox" checked={all} onChange={(e) => include(e.target.checked)} />
              显示缺证项
            </label>
          )}
        </div>
      </header>

      {isOrderScope(view) && (
        <MinuteOrders
          orders={orders}
          scope={view}
          change={change}
          reconstructed={report.reconstructed}
          book={book}
          active={active}
          select={select}
          filter={filter}
        />
      )}

      {tab === '异常明细' && (
        <>
          {!visible.length ? (
            <p className="me-table-empty">{report.accounts.length ? '已核对的窗口暂无异常。' : '本日没有到期的普通模拟账户。'}</p>
          ) : (
            <div className="me-scroll">
              <table aria-label="需要核对的记录">
                <thead>
                  <tr>
                    <th>收线</th>
                    <th>范围</th>
                    <th>发现</th>
                    <th>数量</th>
                    <th>关联证券与时序</th>
                  </tr>
                </thead>
                <tbody>
                  {visible.map((f, i) => (
                    <tr key={i} data-active={f.at === active}>
                      <th>
                        {f.at ? (
                          <button type="button" className="me-cell-pill" aria-pressed={f.at === active} onClick={() => select(f.at!)}>
                            {f.at}
                          </button>
                        ) : (
                          '全天'
                        )}
                      </th>
                      <td title={f.ids.map((id) => `#${id}`).join('、')}>{findingScope(f, book)}</td>
                      <td className={f.incomplete ? '' : 'me-warn'}>
                        {findingText(f)}
                        {f.early && ' · 早于等待时限'}
                      </td>
                      <td>{findingCount(f) || '—'}</td>
                      <td>
                        {f.checkGap ??
                          (f.symbols?.length ? (
                            <>
                              {f.symbols.join('、')}
                              {(f.count ?? 0) > f.symbols.length && ' 等'}
                            </>
                          ) : (
                            f.at && <a href={sourceLink(report.day, f.at)}>核对该时点行情 ↗</a>
                          ))}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <p className="me-table-foot">
            同一收线、同一原因合并显示。账户范围可在上方切换。已用缓存和输入不全仅统计可读档案，缺证无法推断为零。
          </p>
        </>
      )}

      {tab === '逐户核对' && (
        <>
          <div className="me-scroll">
            <table aria-label="模拟账户执行核对">
              <thead>
                <tr>
                  <th>筛选账户</th>
                  <th>类别</th>
                  <th>入账 / 应执行</th>
                  <th>缺失</th>
                  <th>归档 / 实记</th>
                  <th>用缓存 · 只次</th>
                  <th>备用 · 只次</th>
                  <th>输入不全</th>
                  <th>后续取齐</th>
                </tr>
              </thead>
              <tbody>
                {report.accounts.map((a) => (
                  <tr key={a.id} data-active={book === a.id}>
                    <th>
                      <button
                        type="button"
                        className="me-cell-pill"
                        aria-pressed={a.id === book}
                        onClick={() => filter(a.id === book ? 0 : a.id)}
                      >
                        #{a.id}
                      </button>
                    </th>
                    <td>
                      <span className={`me-kind-tag ${a.python ? 'is-python' : 'is-rule'}`}>
                        {a.python ? 'Python' : '规则'}
                      </span>
                    </td>
                    <td>{ratio(a.due - a.missing, a.due)}</td>
                    <td className={a.missing > 0 ? 'me-warn' : ''}>{a.missing}</td>
                    <td>{ratio(a.archived, a.points)}</td>
                    <td className={a.cached > 0 ? 'me-warn' : ''}>
                      {a.archived && (a.cached || !a.unverified) ? count(a.cached) : '缺证'}
                    </td>
                    <td>{a.archived && (a.standby || !a.unverified) ? count(a.standby) : '缺证'}</td>
                    <td className={a.partial > 0 ? 'me-warn' : ''}>{a.archived ? count(a.partial) : '缺证'}</td>
                    <td>{!a.archived || (a.partial && !report.polls.reconciled) ? '缺证' : count(a.recovered)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="me-table-foot">
            应执行以收线前已启动且运行至截止的账户为基准。Python 账户核对收线凭证，规则账户核对完整输入。个人模拟与跨日账户不在范围内。
          </p>
        </>
      )}

      {tab === '行情入口' && <Feed report={report} />}

      {tab === '验收记录' && (
        <>
          <p className="me-table-intro">
            {closed.length
              ? `下表启用后已收盘 ${closed.length} 天，整日验收通过 ${closed.filter((d) => d.session === 'VERIFIED').length} 天。`
              : '尚无启用后已收盘的交易日样本。'}{' '}
            仅统计最近 20 个有记录的交易日。
            {!!state.pastDays?.length && `日期栏另有 ${state.pastDays.length} 天可按账本复核，不计入本表。`}
          </p>
          <div className="me-scroll">
            <table aria-label="最近交易日验收">
              <thead>
                <tr>
                  <th>选择交易日</th>
                  <th>截至</th>
                  <th>最近检查</th>
                  <th>按时 / 到期</th>
                  <th>执行</th>
                  <th>整日验收</th>
                  <th>缺失 / 应执行</th>
                  <th>首个执行异常</th>
                </tr>
              </thead>
              <tbody>
                {state.recent.map((d) => (
                  <tr key={d.day} data-active={report.day === d.day}>
                    <th>
                      <button type="button" className="me-cell-pill" onClick={() => selectDay(d.day)}>
                        {d.day}
                      </button>
                    </th>
                    <td>{d.through}</td>
                    <td>
                      {origins[d.origin]} · {stamp(d.checkedAt)}
                    </td>
                    <td>{d.origin === 'HISTORY' ? '启用前' : ratio(d.onTime, d.expected)}</td>
                    <td>{verdict[d.result]}</td>
                    <td data-verdict={d.session}>{sessionText(d.session)}</td>
                    <td>{ratio(d.missing, d.due)}</td>
                    <td>{d.firstIssue ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="me-table-foot">
            服务在每根收线五分钟后检查，截止后一分钟内完成计为按时。历史复核和停机补验单列，点击时间轴可查首次检查时间。
          </p>
        </>
      )}
    </section>
  );
}
