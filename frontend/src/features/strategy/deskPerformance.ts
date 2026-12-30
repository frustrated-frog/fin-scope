import { api } from '../../shared/api/client';
import type { LedgerReport, ReadyLedger } from './PerformanceLedger';
import type { PaperVersion } from './PaperLab';
import type { EquityObservation } from './ExperimentReturnChart';

const currency = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
export const amount = (value: number | null, signed = false) =>
  value === null ? '—' : (signed && value > 0 ? '+' : '') + currency.format(value);
export const pct = (ratio: number | null) =>
  ratio === null ? '—' : (ratio > 0 ? '+' : '') + (ratio * 100).toFixed(2) + '%';

export function frequency(version?: PaperVersion) {
  const rule = version?.spec.rule;
  return rule?.kind === 'python' && rule.recipe
    ? { DAILY: '日频', WEEKLY: '周频', MONTHLY: '月频' }[rule.recipe.rebalance] : '';
}

export function listedBacktest(version: PaperVersion) {
  return version.hasBacktest !== false && !version.backtestRemovedAt;
}

export function featured(versions: PaperVersion[]) {
  return versions.find(item => {
    const parent = versions.find(row => row.id === item.comparisonId);
    return parent && !parent.comparisonId && frequency(item) && frequency(parent)
      && frequency(item) !== frequency(parent) && item.spec.rule.name === parent.spec.rule.name;
  }) ?? versions.find(item => item.comparisonId) ?? versions[0];
}

export interface DeskPair { current?: ReadyLedger; base?: ReadyLedger; notice?: string }

export async function alignedLedgers(id: number, base: number | undefined, signal: AbortSignal): Promise<DeskPair> {
  const read = (version: number, range = '') =>
    api<LedgerReport>('/api/quant/paper/versions/' + version + '/performance-ledger?source=HISTORY' + range, { signal });
  const [main, other] = await Promise.all([read(id), base ? read(base).catch(() => null) : undefined]);
  if (main.state !== 'READY') {
    return { notice: '该实验尚未积累两个有效收盘点，可在回测详情查看盘中记录。' };
  }
  if (!base || !other || other.state !== 'READY') {
    return { current: main, notice: base ? (other === null ? '对照账本读取失败。' : '对照实验缺少有效收盘点。') : undefined };
  }
  const baseDates = new Set(other.dates);
  const common = main.dates.filter(d => baseDates.has(d)).slice(-61);
  if (common.length < 2) {
    return { current: main, notice: '两组实验没有两个共同收盘日，当前仅展示主实验。' };
  }
  const start = common[0], end = common[common.length - 1];
  const within = (report: ReadyLedger, version: number) => report.start === start && report.end === end
    ? report : read(version, '&start=' + start + '&end=' + end);
  const [current, comparison] = await Promise.all([within(main, id), within(other, base)]);
  if (current.state !== 'READY' || comparison.state !== 'READY') {
    return { current: main, notice: '共同区间账本暂不可用。' };
  }
  return { current, base: comparison };
}

export function ledgerCurve(r: ReadyLedger): EquityObservation[] {
  return [{ at: r.start, equity: r.opening, benchmark: r.marketOpening },
    ...r.rows.map(row => ({ at: row.end, equity: row.closing, benchmark: row.marketClosing }))];
}
