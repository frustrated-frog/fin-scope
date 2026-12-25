import { accountOutcomes } from './PollEvidence';
import type { StockIssue } from './MinuteLedger';

type BookDay = {
  id: number; due: number; pending: number; missing: number; points: number; archived: number; timed: number;
  used: number; cached: number; unusedCached: number; verified: number; invalid: number; unverified: number;
  partial: number; early: number; late: number; mismatch: number; recovered: number;
};
export type DayCheck = {
  result: 'VERIFIED' | 'INCOMPLETE' | 'REVIEW' | 'PENDING' | 'NO_SAMPLE';
  closed: boolean; reconciled: number; accounts: BookDay[];
};
export type PointCheck = {
  stocks?: StockIssue[];
  id: number; state: 'RECORDED' | 'NO_ARCHIVE' | 'MISSING' | 'PENDING' | 'INACTIVE';
  gap?: string | null; started?: string | null; readyAt?: string | null; finishedAt?: string | null;
  firstFullAt?: string | null; reasons?: Record<string, number>; verified?: number; invalid?: number;
  unverified?: number; partial?: boolean; early?: boolean; late?: boolean; mismatch?: boolean; recovered?: boolean;
};
export type SharedFull = { at: string; count: number; verified: boolean };

const results = {
  REVIEW: '需复核', VERIFIED: '账户输入通过', INCOMPLETE: '证据不全', PENDING: '窗口未全部截止', NO_SAMPLE: '无可验收样本',
};
const fields = {
  missing: '缺决策', partial: '部分输入', early: '仍应等待', noArchive: '缺归档', cached: '已用缓存',
  invalid: '输入未通过', unverified: '待核实', recovered: '事后补齐', late: '就绪超时', mismatch: '记录不符',
};
type Field = keyof typeof fields;
export type CheckFilter = { id: number; field: Field };
const count = (n: number) => n.toLocaleString('zh-CN');

export function matches(checks: PointCheck[] | undefined, { id, field }: CheckFilter) {
  const check = checks?.find(row => row.id === id);
  if (field === 'missing') {
    return check?.state === 'MISSING';
  }
  if (field === 'noArchive') {
    return check?.state === 'NO_ARCHIVE';
  }
  if (field === 'cached') {
    return Boolean(check?.reasons?.STALE_FALLBACK);
  }
  return Boolean(check?.[field]);
}

export function filterText(filter: CheckFilter) {
  return '#' + filter.id + ' · ' + fields[filter.field];
}

export function CheckHeader({ day, polls, tracked }: { day: DayCheck; polls: number; tracked: number }) {
  return <>
    <span className={day.result === 'REVIEW' ? 'mn-alert' : ''}>
      {day.closed ? '收盘核验' : '盘中核验'} · {results[day.result]}
    </span>
    <span>{polls ? '入口留存 ' + tracked + '/' + polls + ' 轮' : '无轮询记录'}
      {tracked > 0 && ' · 可逐股核对 ' + day.reconciled + ' 轮'}</span>
  </>;
}

export function AccountDay({ day, filter, choose }: {
  day: DayCheck; filter?: CheckFilter; choose: (filter: CheckFilter) => void;
}) {
  function cell(id: number, field: Field, value: number, display = count(value)) {
    if (!value) {
      return display;
    }
    return <button type="button" className="mn-count" onClick={() => choose({ id, field })}
      aria-pressed={filter?.id === id && filter.field === field}
      aria-label={'筛选 #' + id + ' ' + fields[field] + ' ' + count(value)}>{display}</button>;
  }
  return <div className="mn-ledger">
    <table aria-label="交易日账户验收">
      <thead><tr>
        <th>模拟账户</th><th title="仅计完整运行至截止的窗口">入账 / 到期</th>
        <th>缺决策</th><th>部分输入</th><th title="部分股票缺失时，按现行规则还需等待重试的时点">仍应等待</th>
        <th>归档 / 决策</th><th>通过 / 已用（只次）</th><th>未通过</th><th>待核实</th><th>已用缓存</th><th>未用缓存</th>
      </tr></thead>
      <tbody>{day.accounts.map(row => <tr key={row.id}>
        <th scope="row">#{row.id}{row.pending > 0 && <small> · {row.pending} 待截止</small>}</th>
        <td>{row.due ? (row.due - row.missing) + '/' + row.due : '无到期'}</td>
        <td>{cell(row.id, 'missing', row.missing)}</td>
        <td>{row.archived ? cell(row.id, 'partial', row.partial) : '—'}</td>
        <td>{row.archived ? cell(row.id, 'early', row.early) : '—'}</td>
        <td>{row.points ? cell(row.id, 'noArchive', row.points - row.archived, row.archived + '/' + row.points) : '无决策'}</td>
        {row.archived ? <>
          <td>{count(row.verified)}/{count(row.used)}</td>
          <td>{cell(row.id, 'invalid', row.invalid)}</td>
          <td>{cell(row.id, 'unverified', row.unverified)}</td>
          <td>{cell(row.id, 'cached', row.cached)}</td>
          <td>{count(row.unusedCached)}</td>
        </> : <td colSpan={5}>{row.points ? '缺少可读归档，无法核对输入' : '无输入样本'}</td>}
      </tr>)}</tbody>
    </table>
    <div className="mn-method">
      <span>各账户独立核算。仅复核归档输入，未通过数包含已用缓存。{day.accounts.some(r => r.timed < r.archived) && '部分决策缺少完整时序。'}</span>
      {day.accounts.map(row => (['late', 'mismatch', 'recovered'] as const).map(field =>
        row[field] > 0 && <span key={row.id + field}>#{row.id} {fields[field]} {cell(row.id, field, row[field])}</span>))}
    </div>
  </div>;
}

export function emptyPoint(check?: PointCheck) {
  if (check?.state === 'INACTIVE') {
    return '该窗口未全程运行';
  }
  if (check?.state === 'PENDING') {
    return '等待本窗口截止';
  }
  if (check?.gap === 'NO_POLL') {
    return '无决策点 · 无窗口内轮询记录';
  }
  if (check?.gap === 'NO_CURRENT') {
    return '无决策点 · 各轮当期覆盖均为零';
  }
  return '无决策点' + (check?.gap && accountOutcomes[check.gap] ? ' · 末次记录为' + accountOutcomes[check.gap] : '');
}

function clock(at?: string | null) {
  return at ? at.slice(11, 19) : '缺记录';
}

function verdict(row: PointCheck) {
  if (row.state === 'NO_ARCHIVE') {
    return '缺归档';
  }
  const notes: string[] = [];
  if (row.early) {
    notes.push('仍应等待');
  }
  if (row.partial && !row.early) {
    notes.push('部分输入');
  }
  if (row.mismatch) {
    notes.push('记录不符');
  }
  if (row.late) {
    notes.push('就绪超时');
  }
  if (row.invalid) {
    notes.push('未通过 ' + row.invalid);
  }
  if (row.unverified) {
    notes.push('待核实 ' + row.unverified);
  }
  if (row.recovered) {
    notes.push('事后补齐');
  }
  return notes.join(' · ') || '输入通过';
}

export function DecisionTimes({ checks, shared, reasons }: {
  checks: PointCheck[]; shared?: SharedFull | null; reasons: (items: Record<string, number>) => string;
}) {
  const points = checks.filter(r => r.state === 'RECORDED' || r.state === 'NO_ARCHIVE');
  if (!points.length) {
    return null;
  }
  return <div className="mn-times">
    <table aria-label="账户取价与决策时序">
      <thead><tr><th>账户</th><th>轮次启动</th><th>决策就绪</th><th>处理结束</th>
        <th title="有逐股证据且覆盖该账户全部股票时的首次分发">全池到齐</th><th>按现行规则</th></tr></thead>
      <tbody>{points.map(row => <tr key={row.id}>
        <th scope="row">#{row.id}</th>
        <td title={row.started ?? undefined}>{clock(row.started)}</td>
        <td title={row.readyAt ?? undefined}>{clock(row.readyAt)}</td>
        <td title={row.finishedAt ?? undefined}>{clock(row.finishedAt)}</td>
        <td title={row.firstFullAt ?? undefined}>{row.firstFullAt ? clock(row.firstFullAt) : '未证实'}</td>
        <td className={row.invalid || row.mismatch || row.early || row.late ? 'mn-alert' : ''}>{verdict(row)}</td>
      </tr>)}</tbody>
    </table>
    {points.map(row => row.reasons && Object.keys(row.reasons).length > 0 &&
      <span key={row.id}>#{row.id} {reasons(row.reasons)}</span>)}
    {shared && <p>{clock(shared.at)} 共同轮询首次达到 {shared.count}/{shared.count} 只。
      {!shared.verified && '缺少逐股证据，仅凭时间标签无法确认全池到齐。'}</p>}
  </div>;
}

type Tick = { started: string; current: number | null; requested: number | null };

export function PollTimeline({ day, at, checks, rounds, shared }: {
  day: string; at: string; checks?: PointCheck[]; rounds?: Tick[]; shared?: SharedFull | null;
}) {
  if (!rounds?.length || !checks?.length) {
    return null;
  }
  const start = Date.parse(day + 'T' + at + ':00+08:00');
  const offset = (time: string) => (Date.parse(time) - start) / 1000;
  const pos = (time: string) => Math.min(100, Math.max(0, offset(time) / 3)) + '%';
  const labels = checks.filter((c): c is PointCheck & { started: string; finishedAt: string } =>
    Boolean(c.finishedAt && c.started));
  return <figure className="mn-timeline" aria-label={at + ' 收线后 300 秒时序'}>
    <figcaption><b>{at} 收线</b><span>+150 秒</span><span>+300 秒</span></figcaption>
    <div><span>轮询启动</span><div className="mn-track">
      {rounds.map(r => <i key={r.started} title={clock(r.started) + ' 当期 ' + (r.current ?? '—') + '/' + (r.requested ?? '—')}
        style={{ left: pos(r.started) }} />)}
      {shared && <i className="mn-full" title={'共同轮询首次显示齐全 ' + clock(shared.at)} style={{ left: pos(shared.at) }} />}
    </div><span>{rounds.length} 轮</span></div>
    {labels.map(c => {
      const from = c.started;
      const until = c.finishedAt;
      const batch = rounds.find(r => r.started === from);
      return <div key={c.id}>
        <span>#{c.id} 结束</span>
        <div className="mn-track" title={'启动 ' + clock(from) + '，结束 ' + clock(until)}>
          <b style={{ left: pos(from), right: 'calc(100% - ' + pos(until) + ')' }} />
          <i className="mn-finish" style={{ left: pos(until) }} />
        </div>
        <span>+{offset(until).toFixed(1)} 秒</span>
        {batch && batch.requested && batch.current != null && batch.current < batch.requested
          ? <small>该轮当期 {batch.current}/{batch.requested} 只</small> : null}
      </div>;
    })}
    {shared && <div className="mn-full-label">共同轮询首个完整计数 · +{offset(shared.at).toFixed(1)} 秒</div>}
  </figure>;
}
