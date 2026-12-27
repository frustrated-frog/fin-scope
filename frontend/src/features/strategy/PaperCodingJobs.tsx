import { useEffect, useMemo, useState } from 'react';
import { api } from '../../shared/api/client';

import { PaperResearchEvidence, type Trial } from './PaperResearchEvidence';

interface Job {
  id: number;
  created: string;
  state: string;
  version?: number;
  hypothesis: string;
  log: string[];
  selectionPreview?: {
    source: string;
    first: string | null;
    last: string | null;
    sessions: number;
    clock: string;
    seatBudget: number;
    stages: { label: string; days: number }[];
  } | null;
}

type JobFilter = 'all' | 'done' | 'failed' | 'other';

const endpoint = '/api/quant/paper/versions/jobs';
const DEFAULT_VISIBLE = 6;
const stages: Record<string, string> = {
  QUEUED: '等待执行',
  DATA: '冻结数据',
  CODING: '编写策略',
  DEBUG: '修正代码',
  DEVELOPMENT: '完整开发段回测',
  ASSESS: '研究评议',
  VALIDATING: '留出段验证',
  CONCLUDED: '研究结束',
  WAITING_DATA: '等待新收盘行情',
  BACKTEST: '运行回测',
  DONE: '已完成',
  FAILED: '执行失败'
};

export function PaperCodingJobs({ onOpen }: { onOpen: (id: number) => void }) {
  const [evidence, setEvidence] = useState<Record<number, Trial[]>>({});
  const [jobs, setJobs] = useState<Job[]>([]);
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  const [retrying, setRetrying] = useState<number>();
  const [statusFilter, setStatusFilter] = useState<JobFilter>('all');
  const [expanded, setExpanded] = useState(false);

  useEffect(() => {
    let alive = true;
    let timer: number;
    async function load() {
      try {
        const result = await api<Job[]>(endpoint);
        if (alive) {
          setJobs(Array.isArray(result) ? result : []);
          setError('');
        }
      } catch (e) {
        if (alive) {
          setError(e instanceof Error ? e.message : '任务读取失败');
        }
      } finally {
        if (alive) {
          timer = window.setTimeout(load, 4000);
        }
      }
    }
    void load();
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, [revision]);

  async function retry(id: number) {
    setRetrying(id);
    try {
      await api(`${endpoint}/${id}/retry`, { method: 'POST' });
      setRevision((n) => n + 1);
    } catch (e) {
      setError(e instanceof Error ? e.message : '重新提交失败');
    } finally {
      setRetrying(undefined);
    }
  }

  const counts = useMemo(() => {
    let done = 0;
    let failed = 0;
    let other = 0;
    for (const j of jobs) {
      if (j.state === 'DONE' || j.state === 'CONCLUDED') {
        done++;
      } else if (j.state === 'FAILED') {
        failed++;
      } else {
        other++;
      }
    }
    return { done, failed, other };
  }, [jobs]);

  const filtered = useMemo(() => {
    if (statusFilter === 'all') {
      return jobs;
    }
    if (statusFilter === 'done') {
      return jobs.filter((j) => j.state === 'DONE' || j.state === 'CONCLUDED');
    }
    if (statusFilter === 'failed') {
      return jobs.filter((j) => j.state === 'FAILED');
    }
    return jobs.filter((j) => j.state !== 'DONE' && j.state !== 'CONCLUDED' && j.state !== 'FAILED');
  }, [jobs, statusFilter]);

  if (!jobs.length && !error) {
    return null;
  }

  const visibleJobs = expanded ? filtered : filtered.slice(0, DEFAULT_VISIBLE);
  const hiddenCount = Math.max(0, filtered.length - visibleJobs.length);

  return (
    <section className="quant-readout paper-glass paper-jobs rw-jobs-console" aria-label="Codex 研究任务">
      <header className="rw-jobs-head">
        <div className="rw-jobs-title">
          <h4>Codex 研究任务</h4>
          <span className="rw-count-pill">{jobs.length} 项</span>
          <small>后台执行</small>
        </div>
        <div className="rw-jobs-filters" aria-label="任务状态筛选">
          <button type="button" aria-pressed={statusFilter === 'all'} onClick={() => setStatusFilter('all')}>
            全部 {jobs.length}
          </button>
          <button type="button" aria-pressed={statusFilter === 'done'} onClick={() => setStatusFilter('done')}>
            已完成 {counts.done}
          </button>
          <button type="button" aria-pressed={statusFilter === 'failed'} onClick={() => setStatusFilter('failed')}>
            失败 {counts.failed}
          </button>
          {counts.other > 0 && (
            <button type="button" aria-pressed={statusFilter === 'other'} onClick={() => setStatusFilter('other')}>
              进行中 {counts.other}
            </button>
          )}
        </div>
      </header>
      {error && <p role="alert">{error}</p>}
      <div className={`rw-jobs-list${expanded ? ' is-expanded' : ''}`}>
        {visibleJobs.map((job) => (
          <div key={job.id} className="paper-job">
            <details>
              <summary>
                <span className="paper-job-state" data-state={job.state}>
                  {stages[job.state] ?? job.state}
                </span>
                <strong>{job.hypothesis}</strong>
                <time>{job.created.slice(5, 16).replace('T', ' ')}</time>
              </summary>
              {job.selectionPreview && (
                <section className="paper-selection-preview" aria-label="选股试算">
                  <header>
                    <strong>选股试算</strong>
                    <span>
                      {job.selectionPreview.source} · 每日 {job.selectionPreview.clock}
                    </span>
                  </header>
                  <p>
                    {job.selectionPreview.first ?? '—'} 至 {job.selectionPreview.last ?? '—'} ·{' '}
                    {job.selectionPreview.sessions} 个开发交易日 · 每席预算{' '}
                    {job.selectionPreview.seatBudget.toLocaleString('zh-CN', { maximumFractionDigits: 2 })} 元
                  </p>
                  <ul aria-label="各步仍有候选或配对的天数">
                    {job.selectionPreview.stages.map((s, i) => (
                      <li key={i}>
                        <span>{s.label}</span>
                        <strong>{s.days} 天</strong>
                      </li>
                    ))}
                  </ul>
                </section>
              )}
              {job.state === 'CONCLUDED' &&
                (evidence[job.id] ? (
                  evidence[job.id].length > 0 ? (
                    <PaperResearchEvidence trials={evidence[job.id]} />
                  ) : (
                    <p>本次评议决定继续观察原账户。</p>
                  )
                ) : (
                  <button
                    className="quant-record-link"
                    onClick={async () => {
                      try {
                        const trials = await api<Trial[]>(`${endpoint}/${job.id}/evidence`);
                        setEvidence((old) => ({ ...old, [job.id]: trials }));
                      } catch (e) {
                        setError(e instanceof Error ? e.message : '开发证据读取失败');
                      }
                    }}
                  >
                    查看研究证据
                  </button>
                ))}
              <ol>
                {job.log.map((line, index) => (
                  <li key={index}>{line}</li>
                ))}
              </ol>
            </details>
            {job.state === 'DONE' && job.version && (
              <button className="quant-record-link" onClick={() => onOpen(job.version!)}>
                查看实验 ↗
              </button>
            )}
            {job.state === 'FAILED' && (
              <button className="quant-record-link" disabled={retrying === job.id} onClick={() => retry(job.id)}>
                重新执行
              </button>
            )}
          </div>
        ))}
        {!visibleJobs.length && <p className="rw-jobs-empty">当前筛选条件下暂无研究任务。</p>}
      </div>
      {filtered.length > DEFAULT_VISIBLE && (
        <footer className="rw-jobs-foot">
          <button type="button" className="rw-jobs-more" aria-expanded={expanded} onClick={() => setExpanded((v) => !v)}>
            {expanded ? '收起至最近 6 条' : `展开其余 ${hiddenCount} 条任务（共 ${filtered.length} 条）`}
          </button>
        </footer>
      )}
    </section>
  );
}
