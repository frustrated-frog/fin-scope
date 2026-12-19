import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import type { TrialSource } from './TradeReview';
import { delta, MixAnalysis, pct, rho, type MixDay, type MixSummary } from './MixAnalysis';
import './StrategyMix.css';

const phases = { development: '开发段', holdout: '留出段' } as const;
const methods = { minute: '历史开盘五分钟撮合', daily: '历史日线开盘近似', forward: '已结算前向模拟' };
type Phase = keyof typeof phases;
type Id = { job: number; family: string };
type Member = Id & { name: string; source: TrialSource; rebuilt?: boolean; version?: number };
type Pair = Id & { second: number; partnerFamily: string };
type Query = Id & { source: TrialSource; phase: Phase };
type Props = Query & { onPhase: (phase: Phase) => void; onForward?: () => void; settled?: string };
type Match = MixSummary & { partner: Member };
type Missing = { reason: string };
type Report = Query & {
  minimum: number; minActive: number; maxForward: number; limit: number;
  blocked?: (Missing & { partner: Member })[];
} & (Missing | { anchor: Member; selected: Member; matches: Match[]; rows: MixDay[] });
type Review = Pair & Record<Phase | 'forward', MixSummary | Missing> & {
  historySource: 'minute' | 'daily' | null;
  observation: (MixSummary | Missing) & {
    base?: string; days?: number; createdAt?: string; first?: string; target?: number; pairs?: number; deadline?: string | null;
  };
};

function same(a: Id, b: Id) {
  return a.job === b.job && a.family === b.family;
}

function useReport<T>(body: string, settled?: string) {
  const [attempt, retry] = useState(0);
  const key = JSON.stringify([body, settled, attempt]);
  const [result, set] = useState<{ key: string; data?: T; error?: string }>();
  useEffect(() => {
    const controller = new AbortController();
    api<T>('/api/quant/paper/versions/desk-studies', { method: 'POST', signal: controller.signal, body })
      .then(data => {
        if (!controller.signal.aborted) {
          set({ key, data });
        }
      })
      .catch(error => {
        if (!controller.signal.aborted) {
          set({ key, error: String(error) });
        }
      });
    return () => controller.abort();
  }, [body, key]);
  return { ...(result?.key === key ? result : undefined), refresh: () => retry(n => n + 1) };
}

function Unavailable({ error, retry }: { error?: string; retry: () => void }) {
  return <div className="mx-notice" role="status">
    {error ? <>{error}<button type="button" onClick={retry}>重试</button></> : '正在核对共同收盘、成交与持仓…'}
  </div>;
}

function Check({ job, family, second, partnerFamily, settled }: Pair & { settled?: string }) {
  const { data, error, refresh } = useReport<Review>(JSON.stringify({
    mode: 'alphaMixCheck', version: 1, researchJob: job, researchFamily: family, second, partnerFamily,
  }), settled);
  if (!data) {
    return <Unavailable error={error} retry={refresh} />;
  }
  if (data.job !== job || data.family !== family || data.second !== second || data.partnerFamily !== partnerFamily) {
    return <Unavailable error="核验结果与选中的两项研究不符" retry={refresh} />;
  }
  const watch = data.observation;
  const stages = { ...phases, forward: '前向模拟', observation: '预登记观察' } as const;
  return <section className="mx-check" aria-label="同一组合跨阶段核验">
    <div className="mx-caption">
      <strong>#{job} × #{second} · 各阶段单独计量</strong>
      <span>{data.historySource ? methods[data.historySource] : '历史撮合口径不同'} · 超额与回撤改善单位为百分点</span>
    </div>
    <div className="mx-table">
      <table aria-label="分阶段组合表现">
        <thead><tr><th>区间 / 收益日</th><th>相关</th><th>平均重叠</th><th>同跌</th><th>同回撤</th>
          <th>扣费收益</th><th>超额</th><th>最大回撤</th><th>回撤改善</th></tr></thead>
        <tbody>{(Object.keys(stages) as (keyof typeof stages)[]).map(stage => {
          const d = data[stage];
          return <tr key={stage}>
            <th scope="row">{stages[stage]}{'reason' in d ? null : <> · {d.days} 日<small>{d.base} 至 {d.end}</small></>}</th>
            {'reason' in d ? <td colSpan={8}>{d.reason}</td> : <>
              <td>{rho(d.dependence.rho)}</td><td>{pct(d.risk.meanOverlap)}</td>
              <td>{d.risk.bothDown} 日</td><td>{d.risk.underwater} 日</td><td>{delta(d.combined.net)}</td>
              <td>{delta(d.combined.excess, '百分点')}</td><td>{delta(-d.combined.drawdown)}</td>
              <td>{delta(d.reduction, '百分点')}</td>
            </>}
          </tr>;
        })}</tbody>
      </table>
    </div>
    {(Object.keys(stages) as (keyof typeof stages)[]).map(stage => {
      const d = data[stage];
      if ('reason' in d) {
        return null;
      }
      const notes = [d.dependence.reason, !d.risk.invested && '未同时持仓', d.samePath && '双方权益、持仓和成交完全相同'];
      return notes.some(Boolean) && <div className="mx-note" key={stage}>{stages[stage]} · {notes.filter(Boolean).join(' · ')}</div>;
    })}
    {watch.target && <div className="mx-observation">
      <div><strong>预登记观察</strong><span>{watch.days} / {watch.target} 日</span></div>
      <progress value={watch.days} max={watch.target} aria-label="预登记已共同结算天数" />
      <div>登记于 {watch.createdAt?.slice(0, 16).replace('T', ' ')} · 同批 {watch.pairs} 组 · 基期 {watch.base} 收盘</div>
      <div>从 {watch.first} 起，仅计双方已结算的前 {watch.target} 个交易日。{watch.deadline
        ? `计划截至 ${watch.deadline}。` : '结束日待交易日历确认。'}</div>
    </div>}
    <div className="mx-caption">预登记沿用两套冻结账户的起始持仓和资金。观察期与前向模拟可能重叠，收益及样本天数不可相加。</div>
  </section>;
}

function Candidates({ matches, selected, choose, blocked, limit }: {
  matches: Match[]; selected: Id; choose: (member: Member) => void; blocked: Report['blocked']; limit: number;
}) {
  return <aside className="mx-list" aria-label="可比较策略">
    <div className="mx-caption"><strong>另一策略 · {matches.length}</strong><span>按共同天数排序</span></div>
    <div className="mx-columns"><span>共同日</span><span>相关</span><span>平均重叠</span><span>组合回撤</span></div>
    <div className="mx-peers">
      {matches.map(m => <button type="button" key={m.partner.job + m.partner.family}
        title={`${m.partner.name} · ${m.base} 至 ${m.end} · ${m.dependence.reason ?? '按日扣费收益计算相关性'}`}
        aria-pressed={same(m.partner, selected)} onClick={() => choose(m.partner)}>
        <strong><b>#{m.partner.job}</b> {m.partner.name}</strong>
        <span className="mx-columns"><span>{m.days} 日</span><span>{rho(m.dependence.rho)}</span>
          <span>{pct(m.risk.meanOverlap)}</span>{delta(-m.combined.drawdown)}</span>
      </button>)}
    </div>
    <div className="mx-guide">
      同一撮合来源，最多检查 {limit} 项。各组区间可能不同。空仓或样本不足时不估算相关性。
      <Blocked blocked={blocked} />
    </div>
  </aside>;
}

function Blocked({ blocked }: { blocked: Report['blocked'] }) {
  return blocked?.length ? <details>
    <summary>未纳入 {blocked.length} 项</summary>
    {blocked.map(b => <div key={b.partner.job + b.partner.family}>#{b.partner.job} {b.partner.name} · {b.reason}</div>)}
  </details> : null;
}

export function StrategyMix({ job, family, phase, source, onPhase, onForward, settled }: Props) {
  const stage = [job, family, phase, source, settled].join('/');
  const [selection, choose] = useState<Id & { defaultFor?: string }>();
  const [checkedStage, check] = useState<string>();
  const checking = checkedStage === stage;
  // Pin the first coverage-based match on subsequent stage changes, without refetching its original report.
  const peer = selection?.defaultFor === stage ? undefined : selection;
  const { data, error, refresh, key } = useReport<Report>(JSON.stringify({
    mode: 'alphaMix', version: 1, researchJob: job, researchFamily: family, trialPhase: phase,
    trialSource: source, second: peer?.job, partnerFamily: peer?.family,
  }), settled);
  const report = data && !('reason' in data) ? data : undefined;
  const m = report?.matches.find(row => same(row.partner, report.selected));
  const invalid = data && (data.job !== job || data.family !== family || data.phase !== phase || data.source !== source ||
    (report && (!same(report.anchor, data) || report.anchor.source !== source || report.selected.source !== source ||
      report.selected.job === job || (peer && !same(report.selected, peer)) || !m || m.days !== report.rows.length ||
      !m.days || m.end !== report.rows[m.days - 1].day ||
      report.rows.some((row, i) => row.day <= (i ? report.rows[i - 1].day : m.base)))));
  useEffect(() => {
    if (!invalid && report && !selection) {
      choose({ ...report.selected, defaultFor: stage });
    } else if (selection?.defaultFor && selection.defaultFor !== stage) {
      choose({ job: selection.job, family: selection.family });
    }
  }, [invalid, report, selection, stage]);
  const reset = () => {
    choose(undefined);
    check(undefined);
  };
  return <section className="dr-mix" aria-label="策略互补分析">
    <header>
      <div className="dr-phase" role="group" aria-label="互补分析阶段">
        {(Object.keys(phases) as Phase[]).map(p => <button key={p} type="button"
          aria-pressed={source !== 'forward' && p === phase} onClick={() => {
            if (p !== phase || source === 'forward') {
              check(undefined);
              onPhase(p);
            }
          }}>{phases[p]}</button>)}
        {onForward && <button type="button" aria-pressed={source === 'forward'} onClick={() => {
          if (source !== 'forward') {
            check(undefined);
            onForward();
          }
        }}>前向模拟</button>}
      </div>
      <span>{methods[source]} · 沪深 300{m && !invalid &&
        <> {delta(m.benchmark)}　{m.base} 至 {m.end} 收盘 · {m.days} 个共同收益日</>}</span>
      <button type="button" disabled={!data && !error} onClick={() => {
        if (!invalid && report) {
          choose(report.selected);
        }
        refresh();
      }}>刷新</button>
    </header>
    {invalid || !data ? <Unavailable error={invalid ? '比较结果与所选研究或共同区间不符' : error} retry={refresh} />
      : 'reason' in data ? <div className="mx-notice" role="status">
        {peer && <>#{peer.job} · </>}{data.blocked?.find(b => peer && same(peer, b.partner))?.reason ?? data.reason}
        {peer && <button type="button" onClick={reset}>查看本阶段可选策略</button>}
        <Blocked blocked={data.blocked} />
      </div> : m && <div className="mx-layout">
        <Candidates matches={data.matches} selected={data.selected} choose={value => {
          if (!same(value, data.selected)) {
            check(undefined);
            choose(value);
          }
        }} blocked={data.blocked} limit={data.limit} />
        <div className="mx-report">
          <div className="mx-pair">
            <strong>#{job} × #{data.selected.job}　{data.selected.name}</strong>
            <div className="dr-phase" role="group" aria-label="组合分析视图">
              <button type="button" aria-pressed={!checking} onClick={() => check(undefined)}>逐日比较</button>
              <button type="button" aria-pressed={checking} onClick={() => check(stage)}>跨阶段核验</button>
            </div>
          </div>
          {checking ? <Check job={job} family={family} second={data.selected.job}
            partnerFamily={data.selected.family} settled={settled} /> :
            <MixAnalysis key={key} job={job} second={data.selected.job} data={m} rows={data.rows} />}
          <div className="mx-guide">
            <div>{source === 'forward'
              ? `主账户版本 #${data.anchor.version} / #${data.selected.version} · 最多 ${data.maxForward} 日`
              : data.anchor.rebuilt || data.selected.rebuilt ? '含离线核对的历史持仓' : '回测逐日持仓'}
              {' · '}按两账户实际权益相加，保留各自整手和税费，无资金调拨。</div>
            <div>相关性和日波动至少需 {data.minimum} 个共同收益日，双方各持仓或成交 {data.minActive} 日，且收益有波动。</div>
            <div>平均重叠只看双方均有持仓的收盘，逐股累加较小权益占比。共同回撤指双方均低于各自区间前高。</div>
            <div>回撤改善为两者中较小的最大回撤减去组合最大回撤，正值表示组合回撤小于两者。</div>
          </div>
        </div>
      </div>}
  </section>;
}
