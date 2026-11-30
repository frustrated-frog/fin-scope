import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import type { PaperVersion } from './PaperLab';

interface Decision { code: string; side: string; action: string; reason: string; quantity?: number }
export interface ExecutionEvent {
  at: string; name: string; side?: string; action: string; reason: string; quantity?: number;
}
interface Snapshot {
  day: string;
  daySummary?: { pnl: number; at: string; fills: number; decisions?: { action: string; count: number }[] } | null;
  executionHealth?: { date: string; days: { date: string; missed: number; missingTimes?: string[] }[] } | null;
  stockNames?: Record<string, string>;
  daily?:{ at:string; equity:number }[];
  points: { at: string; events: Decision[] }[];
}
export function monitorSnapshot(data: Snapshot) {
  const events: ExecutionEvent[] = [];
  for (const point of data.points) {
    for (const event of point.events) {
      events.push({ ...event, at: point.at, name: data.stockNames?.[event.code] || '名称待补' });
    }
  }
  const health = data.executionHealth;
  const healthDay = health?.days.find(d => d.date === health.date);
  const recent = events.filter(event => event.action === '成交' || event.action === '未成交');
  for (const session of health?.days ?? []) {
    const missing = session.missingTimes;
    if (missing?.length) {
      recent.push({ at: session.date + 'T' + missing[missing.length - 1] + ':00+08:00', action: '漏跑',
        name: '到期时点未执行', reason: session.date + ' 共 ' + session.missed + ' 个时点缺少执行记录' });
    }
  }
  const summary = data.daySummary;
  return { signals:events.filter(e=>e.action==='信号'), trend:(data.daily??[]).slice(-20), day: data.day, at: summary?.at, pnl: summary?.pnl, fills: summary?.fills,
    blocked: summary?.decisions?.reduce((sum, group) => sum + (group.action === '未成交' ? group.count : 0), 0),
    healthDay: healthDay?.date, missed: healthDay?.missed, latest: events[events.length - 1], recent };
}

export function useAccountMonitors(accounts: PaperVersion[]) {
  const [snapshots, setSnapshots] = useState<Record<number, ReturnType<typeof monitorSnapshot> | null>>({});
  const signature = accounts.map(v => v.id).sort((a,b) => a-b).join(',');
  useEffect(() => {
    if (!signature) {
      return;
    }
    const ctrl = new AbortController();
    let timer: number;
    async function update() {
      const pending = signature.split(',').map(Number);
      async function worker() {
        for (let id = pending.shift(); id !== undefined && !ctrl.signal.aborted; id = pending.shift()) {
          const accountId = id;
          try {
            const detail = await api<Snapshot>('/api/quant/paper/versions/' + id, { signal: ctrl.signal });
            const snapshot = monitorSnapshot(detail);
            if (!ctrl.signal.aborted) {
              setSnapshots(previous => ({ ...previous, [accountId]: snapshot }));
            }
          } catch {
            if (!ctrl.signal.aborted) {
              setSnapshots(previous => ({ ...previous, [accountId]: null }));
            }
          }
        }
      }
      await Promise.all(Array.from({ length: Math.min(3, pending.length) }, worker));
      if (!ctrl.signal.aborted) {
        timer = window.setTimeout(update, 60_000);
      }
    }
    void update();
    return () => { ctrl.abort(); window.clearTimeout(timer); };
  }, [signature]);
  return snapshots;
}
