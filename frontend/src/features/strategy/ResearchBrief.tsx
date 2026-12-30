import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import { studyText, type Study, type StudyPage } from './AutonomousStudies';
import { methodName } from './StudyEvidence';
import './FinancialStatistics.css';

function briefValues(study?: Study) {
  const m = study?.evidence?.metrics;
  if (!m) {
    return [];
  }
  if ('groups' in m) {
    return m.groups.map((g) => ({
      name: g.state === 'UP' ? '上涨日相关性' : '下跌日相关性',
      value: g.mean,
      label: g.mean.toFixed(3),
    }));
  }
  if ('methods' in m) {
    return m.methods.flatMap((r) =>
      r.vol == null
        ? []
        : [{ name: `${methodName[r.method]}预计波动`, value: r.vol, label: `${(r.vol * 100).toFixed(2)}%` }],
    );
  }
  if ('levels' in m) {
    return m.levels.map((level) => ({
      name: `${level.capital / 10000} 万元`,
      value: level.net,
      label: `${(level.net * 100).toFixed(2)}%`,
    }));
  }
  if ('legs' in m) {
    return m.legs.map((l) => ({
      name: methodName[l.method],
      value: l.net,
      label: `${(l.net * 100).toFixed(1)}%`,
    }));
  }
  return [
    { name: '扣费前盈亏', value: m.beforeFees },
    { name: '扣费后盈亏', value: m.net },
  ].map((row) => ({ ...row, label: `¥ ${row.value.toFixed(2)}` }));
}

export function ResearchBrief({
  onStudies,
  onStatistics,
  onCapital,
  onBasket,
}: {
  onStudies: (id?: number) => void;
  onStatistics: () => void;
  onCapital?: () => void;
  onBasket?: () => void;
}) {
  const [study, setStudy] = useState<Study>();
  const [status, setStatus] = useState('正在读取已发表的研究…');
  const today = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai' }).format(new Date());

  useEffect(() => {
    const ctrl = new AbortController();
    async function read() {
      const page = await api<StudyPage>('/api/quant/research-center', { signal: ctrl.signal });
      const rows = page.items?.filter((s) => s.state === 'PUBLISHED' && s.report) ?? [];
      const item = rows.find((s) => s.trigger_key === `daily:${today}`) ?? rows[0] ?? page.highlights?.[0];
      if (ctrl.signal.aborted) {
        return;
      }
      setStudy(item);
      setStatus('暂无已发表的研究');
      if (item) {
        const detail = await api<Study>(`/api/quant/research-center/${item.id}`, { signal: ctrl.signal });
        if (!ctrl.signal.aborted) {
          setStudy(detail);
        }
      }
    }
    void read().catch(() => {
      if (!ctrl.signal.aborted) {
        setStatus('研究摘要暂时无法读取');
      }
    });
    return () => ctrl.abort();
  }, [today]);

  const values = briefValues(study);
  const extent = Math.max(...values.map((r) => Math.abs(r.value)), 0.000001);
  const isToday = study?.trigger_key === `daily:${today}`;
  const findingCopy = study?.report?.finding ? studyText(study.report.finding) : '';

  return (
    <section className="fs-brief" aria-label="研究入口">
      <header className="fs-brief-header">
        <div className="fs-brief-eyebrow">
          <span className="fs-brief-kicker">AI AUTONOMOUS RESEARCH</span>
          <span className="fs-brief-badge">{isToday ? '今日 AI 研究' : '最新 AI 研究'}</span>
        </div>
        <button type="button" className="fs-all" onClick={() => onStudies()}>
          全部研究 →
        </button>
      </header>

      <div className="fs-brief-body">
        <div className="fs-brief-copy">
          {study ? (
            <button type="button" className="fs-brief-title" onClick={() => onStudies(study.id)}>
              {studyText(study.plan?.title)} <span>↗</span>
            </button>
          ) : (
            <p className="fs-brief-empty">{status}</p>
          )}
          {findingCopy && <p className="fs-brief-finding">{findingCopy}</p>}
        </div>

        {!!values.length && (
          <div className="fs-mini" aria-label="核心定量证据">
            {values.map((row) => (
              <div key={row.name}>
                <small>{row.name}</small>
                <i>
                  <b
                    data-neg={row.value < 0}
                    style={{
                      width: `${(Math.abs(row.value) / extent) * 48}%`,
                      left: row.value < 0 ? 'auto' : '50%',
                      right: row.value < 0 ? '50%' : 'auto',
                    }}
                  />
                </i>
                <strong>{row.label}</strong>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="fs-portals">
        {onBasket && (
          <button type="button" className="fs-open" onClick={onBasket}>
            <strong>多策略组合观察 ↗</strong>
            <small>组合净值 · 持仓穿透 · 盈亏贡献</small>
          </button>
        )}
        {onCapital && (
          <button type="button" className="fs-open" onClick={onCapital}>
            <strong>择时与资金管理 ↗</strong>
            <small>仓位对照 · 模拟观察</small>
          </button>
        )}
        <button type="button" className="fs-open" onClick={onStatistics}>
          <strong>金融统计与组合研究 ↗</strong>
          <small>收益分布 · 市场状态 · 资产定价</small>
        </button>
      </div>
    </section>
  );
}
