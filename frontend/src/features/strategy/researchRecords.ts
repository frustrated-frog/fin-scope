import { useEffect, useRef, useState } from 'react';
import { api } from '../../shared/api/client';
import { ledgerCurve, pct } from './deskPerformance';
import type { EquityObservation } from './ExperimentReturnChart';
import type { LedgerReport } from './PerformanceLedger';
import type { PaperVersion } from './PaperLab';
import type { QuantExperiment, QuantStrategySpec } from './quantTypes';
import { legName, methods } from './CapitalStudy';
import { allocations, bases, families, frequencies, intervals } from './ClassicStrategies';

import type { AlphaVersion } from './alphaCatalog';

export interface ResearchRecord {
  alpha?: AlphaVersion;
  key: string; id: number; name: string; status: string; created?: string;
  paper?: PaperVersion; daily?: QuantExperiment; spec?: QuantStrategySpec | null;
}

export interface ResultSeries {
  curve: EquityObservation[]; start: string; end: string;
  net: number; excess: number | null; drawdown: number | null; fees: number | null; benchmark: string;
}

async function readResult(record: ResearchRecord, signal: AbortSignal): Promise<ResultSeries | null> {
  if (record.alpha || record.paper?.hasBacktest === false) {
    return null;
  }
  if (record.paper) {
    const r = await api<LedgerReport>('/api/quant/paper/versions/' + record.id + '/performance-ledger?source=HISTORY', { signal });
    if (r.state !== 'READY') {
      return null;
    }
    return { curve: ledgerCurve(r), start: r.start, end: r.end, net: r.net / r.opening,
      excess: r.gap === null ? null : r.gap / r.opening, fees: r.fees, drawdown: r.maxDrawdown, benchmark: '沪深300' };
  }
  if (record.daily?.status !== 'SUCCEEDED') {
    return null;
  }
  const experiment = record.daily.result ? record.daily : await api<QuantExperiment>('/api/quant/experiments/' + record.id, { signal });
  const result = experiment.result;
  if (!result?.equityCurve.length) {
    return null;
  }
  const curve = result.equityCurve.map(point => ({ at: point.tradeDate, equity: point.portfolioNav, benchmark: point.benchmarkNav }));
  return { curve, start: curve[0].at, end: curve[curve.length - 1].at, net: result.metrics.totalReturn,
    excess: result.metrics.excessReturn, fees: result.trades.reduce((sum, trade) => sum + trade.fee, 0),
    drawdown: Math.abs(result.metrics.maxDrawdown), benchmark: '股票池等权' };
}

// Historical versions are immutable. Read only visible records and keep completed summaries while browsing pages.
export function useRecordResults(records: ResearchRecord[]) {
  const cache = useRef(new Map<string, ResultSeries | null>());
  const [results, setResults] = useState<Record<string, ResultSeries | null | 'error'>>({});
  const [attempt, retry] = useState(0);
  const ids = records.map(r => r.key + '/' + (r.daily?.status ?? '')).sort().join(',');
  const latest = useRef(records);
  latest.current = records;
  useEffect(() => {
    const ctrl = new AbortController();
    const pending = latest.current.filter(r => !r.alpha && !cache.current.has(r.key));
    async function work() {
      for (let record = pending.shift(); record && !ctrl.signal.aborted; record = pending.shift()) {
        const key = record.key;
        try {
          const result = await readResult(record, ctrl.signal);
          if (!ctrl.signal.aborted) {
            if (record.paper || record.daily?.status === 'SUCCEEDED') {
              cache.current.set(key, result);
            }
            setResults(previous => ({ ...previous, [key]: result }));
          }
        } catch {
          if (!ctrl.signal.aborted) {
            setResults(previous => ({ ...previous, [key]: 'error' }));
          }
        }
      }
    }
    void Promise.all(Array.from({ length: Math.min(3, pending.length) }, work));
    return () => ctrl.abort();
  }, [ids, attempt]);
  return { results, retry: () => retry(n => n + 1) };
}

export function recordSettings(record: ResearchRecord): Record<string, string> {
  if (record.alpha) {
    return {调仓:"开盘", 资金分配:"每股 ≤ 1/3", 持股上限:"3"};
  }
  const version = record.paper;
  if (!version) {
    const spec = record.spec;
    return {
      '引擎': '日频', '股票池': record.daily?.datasetName ?? (spec ? '数据集 #' + spec.datasetId : '—'),
      '基准': '股票池等权', '调仓': spec ? '每 ' + spec.portfolio.rebalanceEvery + ' 日' : '—',
      '持股上限': spec ? String(spec.portfolio.topN) : '—',
      '因子': spec?.factors.map(f => f.code + ' × ' + f.weight).join(' / ') || '—',
    };
  }
  const { rule, capital, codes, source } = version.spec;
  const recipe = rule.kind === 'python' ? rule.recipe : undefined;
  const settings: Record<string, string> = {
    '引擎': rule.kind === 'python' ? (version.modelFeatures?.length ? '多因子模型' : 'Python') : '盘中规则',
    '本金': capital.toLocaleString('zh-CN') + ' 元', '股票池': source, '名单数': codes.length + ' 只',
  };
  if (recipe) {
    Object.assign(settings, {
      '调仓': frequencies[recipe.rebalance], '持股上限': String(recipe.holdings), '资金分配': allocations[recipe.allocation],
      '信号周期': intervals[recipe.period], '观察窗口': recipe.window + ' 根', '流动性候选': String(recipe.poolSize),
      '目标仓位': pct(recipe.exposure).replace('+', ''), '单股上限': pct(recipe.maxWeight).replace('+', ''),
      '基础范围': bases[recipe.base], '策略类型': families[recipe.family][0], '最低成交额': String(recipe.minTurnover),
      '费用上限 (bp)': String(recipe.maxFeeBps ?? '—'), '风控窗口': String(recipe.riskWindow ?? '—'),
      '波动目标': pct(recipe.targetVol ?? null), '止损阈值': pct(recipe.stopLoss ?? null), '回撤阈值': pct(recipe.drawdownStop ?? null),
    });
  } else if (rule.kind !== 'python') {
    Object.assign(settings, { '持股上限': String(rule.slots), '入场分数': String(rule.entry), '退出分数': String(rule.exit),
      '因子': rule.terms.map(t => t.feature + '(' + t.window + ') × ' + t.weight).join(' / ') });
  }
  if (rule.kind === 'python' && rule.capitalPolicy) {
    const { method, leg } = rule.capitalPolicy;
    settings['仓位方法'] = methods[method as keyof typeof methods] ?? method;
    settings['仓位方案'] = legName[leg as keyof typeof legName] ?? leg;
    settings['固定仓位参数'] = pct(rule.capitalPolicy.fixed);
  }
  return settings;
}
