import type { EventType } from './reactionTypes';

export const boardViews = {
  DAY: '今日观察', RADAR: '事件雷达', STOCK: '个股观察', PERFORMANCE: '市场反应', HISTORY: '历史研究', FOLLOWING: '我的跟踪',
} as const;

export type DeskView = keyof typeof boardViews | 'FAILED';

export type EventRow = {
  id: number;
  code: string;
  name?: string;
  title: string;
  publishedAt?: string;
  subtype?: string;
  role: string;
  relation?: string;
  linked: number;
  followed: boolean;
  failed: boolean;
  ended: boolean;
  sessions: number;
  firstSession?: string;
  lastSession?: string;
  relativePp?: number;
  pp1?: number;
  pp3?: number;
  pp5?: number;
  drawdownPct?: number;
};

export type ResearchGroup = {
  subtype: string;
  samples: number;
  events: number;
  positive: number;
  median?: number;
  lower?: number;
  upper?: number;
  medianDrawdown?: number;
};

export type Board = {
  revision: number;
  date: string;
  totals: { stocks: number; tracking: number; waiting: number; failed: number; followed: number;
    dayEvents: number; dayStocks: number; latestClose?: string };
  days: { date: string; events: number }[];
  movers: EventRow[];
  total: number;
  rows: EventRow[];
  distributions: ResearchGroup[];
};

export interface BoardFilters {
  day: string;
  type: EventType | '';
  subtype: string;
  search: string;
  sessions: number;
  primaryOnly: boolean;
  ascending: boolean;
  page: number;
}

export const chinaDay = () => new Intl.DateTimeFormat('en-CA', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
}).format(new Date());

export function dayOffset(day: string, delta: number) {
  const instant = Date.parse(day + 'T00:00:00Z');
  return new Date(instant + 86400000 * delta).toISOString().slice(0, 10);
}

export function tone(value?: number | null) {
  return value == null || !Number.isFinite(value) || value === 0 ? '' : value > 0 ? 'positive' : 'negative';
}
