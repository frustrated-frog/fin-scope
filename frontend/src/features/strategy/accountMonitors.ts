import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import type { PaperPoint, PaperVersion } from './PaperLab';

interface Decision { code: string; side: string; action: string; reason: string; quantity?: number }
export interface ExecutionEvent {
  at: string; name: string; side?: string; action: string; reason: string; quantity?: number;
}
type Checks = Pick<PaperPoint, 'at' | 'entryCashBlocks' | 'orderWindowBlocks'>;

export function unsubmitted(point: Checks) {
  const cash = Object.entries(point.entryCashBlocks ?? {}).map(([code, { budget, minimum }]) => ({
    at: point.at, available: '', action: '未提交', side: 'BUY', code,
    reason: `一手含费需 ¥${minimum.toFixed(2)}，可用预算 ¥${budget.toFixed(2)}，还差 ¥${(minimum - budget).toFixed(2)}。`,
  }));
  const expired = (point.orderWindowBlocks ?? []).map(code => ({
    at: point.at, available: '', action: '未提交', side: '', code,
    reason: '委托有效期内已无完整的五分钟撮合窗口。',
  }));
  return [...cash, ...expired];
}

export interface ExecutionDay {
  date: string;
  missed: number;
  missingTimes?: string[];
  actionWaitTimes?: string[];
  lastActionGap?: { at: string; captured: string; prices: Record<string, number> };
}

export function missedGroups(session: ExecutionDay) {
  const waiting = new Set(session.actionWaitTimes);
  const times = session.missingTimes ?? [];
  return [
    { name: '公司行为待核验', times: times.filter(time => waiting.has(time)), reason: '已收到行情，等待权益核验，未结算' },
    { name: '到期时点未执行', times: times.filter(time => !waiting.has(time)), reason: '缺少执行记录' },
  ].filter(group => group.times.length);
}

interface Snapshot {
  day: string;
  daySummary?: { pnl: number; fees?: number; blocked?: number; at: string; fills: number; decisions?: { action: string; count: number }[] } | null;
  executionHealth?: { date: string; days: ExecutionDay[] } | null;
  stockNames?: Record<string, string>;
  daily?:{ at:string; equity:number }[];
  points: (Checks & { events: Decision[] })[];
}
export function monitorSnapshot(data: Snapshot) {
  const events: ExecutionEvent[] = [];
  for (const point of data.points) {
    for (const event of point.events) {
      events.push({ ...event, at: point.at, name: data.stockNames?.[event.code] || event.code });
    }
  }
  const skipped = data.points.flatMap(unsubmitted).map(e => ({ ...e, name: data.stockNames?.[e.code] || e.code }));
  const health = data.executionHealth;
  const healthDay = health?.days.find(d => d.date === health.date);
  const recent: ExecutionEvent[] = [...events.filter(event => event.action === '成交' || event.action === '未成交'), ...skipped];
  for (const session of health?.days ?? []) {
    for (const group of missedGroups(session)) {
      recent.push({ at: session.date + 'T' + group.times[group.times.length - 1] + ':00+08:00', action: '漏跑',
        name: group.name, reason: session.date + ' 共 ' + group.times.length + ' 个时点' + group.reason });
    }
  }
  const summary = data.daySummary;
  return { signals:events.filter(e=>e.action==='信号'), trend:(data.daily??[]).slice(-20), day: data.day, at: summary?.at, pnl: summary?.pnl, fills: summary?.fills,
    fees: summary?.fees, skipped: skipped.length,
    blocked: summary?.blocked ?? summary?.decisions?.reduce((sum, group) => sum + (group.action === '未成交' ? group.count : 0), 0),
    healthDay: healthDay?.date, missed: healthDay?.missed, actionMissed: healthDay?.actionWaitTimes?.length ?? 0,
    latest: events[events.length - 1], recent };
}

export function useAccountMonitors(accounts: PaperVersion[]) {
  const [snapshots, setSnapshots] = useState<Record<number, ReturnType<typeof monitorSnapshot> | null>>({});
  const signature = accounts.map(v => v.id).sort((a,b) => a-b).join(',');
  useEffect(() => {
    if (!signature) {
      setSnapshots({});
      return;
    }
    const ctrl = new AbortController();
    let timer: number;
    async function update() {
      const ids = signature.split(',').map(Number);
      const next: typeof snapshots = {};
      for (let start = 0; start < ids.length; start += 200) {
        const accountIds = ids.slice(start, start + 200);
        try {
          const data = await api<{accounts: Record<number, Snapshot>; stockNames?: Record<string,string>}>(
            '/api/quant/paper/versions/desk-studies', {
              method: 'POST', signal: ctrl.signal,
              body: JSON.stringify({ mode: 'accountMonitor', version: 1, accountIds }),
            });
          for (const id of accountIds) {
            const session = data.accounts[id];
            next[id] = session ? monitorSnapshot({ ...session, stockNames: data.stockNames }) : null;
          }
        } catch {
          for (const id of accountIds) {
            next[id] = null;
          }
        }
        if (ctrl.signal.aborted) {
          return;
        }
      }
      if (!ctrl.signal.aborted) {
        setSnapshots(next);
        timer = window.setTimeout(update, 60_000);
      }
    }
    void update();
    return () => { ctrl.abort(); window.clearTimeout(timer); };
  }, [signature]);
  return snapshots;
}
