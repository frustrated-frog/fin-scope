export type EventType = 'EARNINGS' | 'CONTRACT' | 'REPURCHASE' | 'COMPANY_EVENT' | 'POLICY';
export type SampleState = 'DRAFT' | 'OBSERVING' | 'ARCHIVED';
export type WindowStatus = 'READY' | 'NOT_DUE' | 'MISSING_DATA' | 'SUSPENDED';
export type PathType = 'RECOVERED' | 'PEAK_GIVEBACK' | 'OBSERVING' | 'PERSISTENT_STRENGTH' | 'GIVEBACK' | 'DELAYED_STRENGTH' | 'RELATIVE_WEAKNESS' | 'NO_CLEAR_PATTERN';
export interface ReactionPoint {
  close?: number | null;
  adjustedClose?: number | null;
  volume?: number | null;
  amount?: number | null;
  session: number;
  tradeDate: string;
  status: WindowStatus;
  stockReturnPct?: number | null;
  benchmarkReturnPct?: number | null;
  relativeReturnPp?: number | null;
}
export interface ReactionWindow extends Omit<ReactionPoint, 'session' | 'tradeDate'> {
  sessions: number;
  endDate: string;
}
export interface ReactionCalculation {
  profile?: ReactionProfile;
  methodVersion: string;
  benchmarkCode: string;
  benchmarkName: string;
  adjustment: string;
  stockSource: string;
  benchmarkSource: string;
  stockQuality: string;
  benchmarkQuality: string;
  stockAsOf: string;
  benchmarkAsOf: string;
  baselineDate: string;
  firstSession: string;
  calculatedAt: string;
  pathType: PathType;
  warnings: string[];
  points: ReactionPoint[];
  windows: ReactionWindow[];
}
export interface ReactionSample {
  excluded?: boolean;
  resolutionStatus?: string;
  resolutionCandidates?: Array<{code: string; name: string}>;
  id: number;
  majorEventId?: number | null;
  sourceIdentity?: string;
  automatic?: boolean;
  eventSubtype?: string;
  caseSubtype?: string;
  ruleEvidence?: string;
  fact?: string;
  followed?: boolean;
  discoveryIssue?: string;
  sourceOriginType: string;
  sourceOriginKey: string;
  title: string;
  summary?: string;
  sourceUrl?: string;
  occurredDate?: string;
  firstCapturedAt?: string;
  registeredAt: string;
  instrumentCode: string;
  instrumentName?: string;
  eventType?: EventType;
  publishedAt?: string;
  relationNote?: string;
  state: SampleState;
  historicalBackfill: boolean;
  revision: number;
  calculation?: ReactionCalculation;
  lastAttemptAt?: string;
  refreshError?: string;
}
export interface ReactionCandidate {
  majorEventId: number;
  title: string;
  summary?: string;
  sourceUrl?: string;
  occurredDate?: string;
  suggestedType: EventType;
}
export const eventLabels: Record<EventType, string> = { EARNINGS: '业绩披露', CONTRACT: '合同与订单', REPURCHASE: '股份回购', COMPANY_EVENT: '公司动态', POLICY: '政策关联' };
export const statusLabels: Record<WindowStatus, string> = {
  READY: '已完成', NOT_DUE: '尚未到期', MISSING_DATA: '行情缺失', SUSPENDED: '无成交／可能停牌'
};
export const pathLabels: Record<PathType, string> = {
  RECOVERED: '下探后修复', PEAK_GIVEBACK: '阶段高点后回吐',
  OBSERVING: '等待完整窗口', PERSISTENT_STRENGTH: '首日优势保留', GIVEBACK: '首日走强后回吐',
  DELAYED_STRENGTH: '后续逐渐走强', RELATIVE_WEAKNESS: '相对走弱', NO_CLEAR_PATTERN: '未见明确路径'
};
export function signed(value?: number | null, unit = '') {
  return value == null || !Number.isFinite(value) ? '—' : `${value > 0 ? '+' : ''}${value.toFixed(2)}${unit}`;
}
export function dateTime(value?: string) {
  return value ? value.replace('T', ' ').slice(0, 16) : '未记录';
}
export function sourceHref(value?: string) {
  try {
    const url = new URL(value || '');
    return ['https:', 'http:'].includes(url.protocol) ? url.href : undefined;
  } catch {
    return undefined;
  }
}

export interface DiscoveryStatus {
  running: boolean;
  lastCompletedAt?: string;
  captured: number;
  resolved: number;
  message: string;
}

export function beforeEventReturn(sample: ReactionSample) {
  const start = sample.calculation?.points.find(point => point.session === -5)?.stockReturnPct;
  return start == null || start <= -100 ? undefined : (1 / (1 + start / 100) - 1) * 100;
}

export interface ReactionProfile {
  observedSessions: number;
  windowEnded: boolean;
  dataComplete: boolean;
  hasGaps: boolean;
  beforeStockPct?: number;
  beforeBenchmarkPct?: number;
  beforeRelativePp?: number;
  firstRelativePp?: number;
  currentRelativePp?: number;
  peakRelativePp?: number;
  peakSession?: number;
  givebackPp?: number;
  maxDrawdownPct?: number;
  firstVolumeRatio?: number;
  currentVolumeRatio?: number;
  summary: string;
}
export interface ReactionChange {
  id: number;
  sampleId: number;
  title: string;
  instrumentName: string;
  changeType: string;
  tradeDate: string;
  detectedAt: string;
  summary: string;
  followed: boolean;
}
export interface ReactionSource {
  versionId?: number;
  body?: string;
  originType: string;
  originKey: string;
  title: string;
  url?: string;
  publishedAt?: string;
  capturedAt?: string;
}
export interface ReactionComparisonGroup {
  baseCandidateCount?: number;
  unknownComparabilityCount?: number;
  criteria: string;
  relaxed: boolean;
  eventCount: number;
  sampleCount: number;
  completeCount: number;
  completeEventCount?: number;
  positiveCount?: number;
  notDueCount: number;
  missingCount: number;
  median?: number;
  lowerQuartile?: number;
  upperQuartile?: number;
  cases: Array<{ sampleId: number; title: string; instrumentName: string; instrumentCode: string; publishedAt: string; matchReason: string; calculation: ReactionCalculation }>;
}
export type RelatedEvent = { sampleId: number; title: string; subtype: string; publishedAt: string };
export interface ReactionHistoryComparison {
  asOf?: string;
  unavailableReason?: string;
  sessions: number;
  sameCompany: ReactionComparisonGroup;
  otherCompanies: ReactionComparisonGroup;
  relatedStages?: RelatedEvent[];
}

export const subtypeLabels: Record<string, string> = {
  EARNINGS_FORECAST: '业绩预告', EARNINGS_REVISION: '业绩修正', EARNINGS_REPORT: '业绩报告',
  CONTRACT_PROPOSED: '拟议合同', CONTRACT_DENIED: '合同否认／澄清',
  CONTRACT_SIGNED: '合同签署', CONTRACT_AWARDED: '正式中标', CONTRACT_AMENDED: '合同变更', CONTRACT_TERMINATED: '合同终止',
  REPURCHASE_PLAN: '回购预案', REPURCHASE_FINANCING: '回购融资支持', REPURCHASE_SHAREHOLDERS: '回购股东披露',
  REPURCHASE_PROGRESS: '回购进展', REPURCHASE_COMPLETED: '回购结束', REPURCHASE_TERMINATED: '回购终止',
  DIRECT_COMPANY_ACTION: '公司动态', POLICY_BUSINESS_SCOPE: '政策关联',
  OPERATING_UPDATE: '经营进展', UNCLASSIFIED: '未分类'
};

export type WorkspaceView = 'TRACKING' | 'HISTORY' | 'PENDING' | 'EXCLUDED';
export interface ReactionStockSummary {
  code: string;
  name?: string | null;
  trackingCount: number;
  historyCount: number;
  latestTitle: string;
  relationNote?: string;
  relativePp?: number;
  sessions?: number;
  failed?: boolean;
  latestPublishedAt?: string | null;
  latestSubtype?: string | null;
}
export interface ReactionStockPage {
  items: ReactionStockSummary[];
  matchedStock?: { code: string; name?: string | null } | null;
  total: number;
  anchor: number;
  revision: number;
  page: number;
  size: number;
}
export interface ReactionEventPage {
  automaticEvents?: number;
  linkedEvents?: number;
  oldestPendingAt?: string;
  items: ReactionSample[];
  counts: Partial<Record<WorkspaceView, number>>;
  pendingReasons: Record<string, number>;
  stockCounts: Record<string, number>;
  stockNames: Record<string, string>;
  caseReportCounts?: Record<string, number>;
  total: number;
  anchor: number;
  revision: number;
  page: number;
  size: number;
}
export const resolutionLabels: Record<string, string> = {
  PENDING: '等待自动识别', RESOLVED: '已关联', TIME_MISSING: '时间待补全',
  NO_SUBJECT: '未找到直接关联公司', AMBIGUOUS: '公司身份有歧义', LOOKUP_UNAVAILABLE: '关联服务暂不可用'
};
export function reactionHref(sample: ReactionSample) {
  const params = new URLSearchParams();
  if (sample.sourceIdentity) {
    params.set('reactionEvent', sample.sourceIdentity);
    if (sample.instrumentCode) {
      params.set('reactionStock', sample.instrumentCode);
    }
  } else {
    params.set('reactionSample', String(sample.id));
  }
  return `?${params}`;
}
