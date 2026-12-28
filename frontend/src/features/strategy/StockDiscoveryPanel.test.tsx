import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { apiResponse } from '../../test/apiEnvelope';
import { StockDiscoveryPanel } from './StockDiscoveryPanel';
import { StockDiscoveryFailure } from './StockDiscoveryFailure';

const marketContext = {
  businessDate: '2026-08-21', transitionCode: 'REPAIR_EXPANSION' as const,
  transitionLabel: '修复正在扩散', riskPosture: 'BALANCED' as const,
  preferredSectors: ['创新药', '贵金属'], avoidSectors: ['半导体'],
  chasePolicy: 'PULLBACK_ONLY' as const, summary: '宽度、成交压力与家数动量同步改善'
};

test('presents the latest automatic selection without a manual refresh action', async () => {
  const onOpenResearch = vi.fn();
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const path = String(input);
    if (path === '/api/quant/stock-discoveries/status') {
      return apiResponse({ status: 'RUNNING', runId: 10, businessDate: '2026-08-17' });
    }
    if (path === '/api/quant/stock-discoveries/accuracy') {
      return apiResponse({
        schemaVersion: 'stock-discovery-evaluation-v1', asOfDate: '2026-08-20', horizonDays: 5,
        status: 'ACCUMULATING', conclusion: '真实样本尚少，继续积累，不提前宣称优势。',
        maturedRunCount: 1, maturedCandidateCount: 2, maturedFinalCount: 1, pendingCount: 12,
        probabilityQuality: { sampleCount: 1, brierScore: .21, brierSkillScore: .03, logLoss: .62, accuracy: 1, expectedCalibrationError: .14, baselineProbability: 1 },
        reliabilityBins: [
          { lowerBound: 0, upperBound: .2, count: 0 }, { lowerBound: .2, upperBound: .4, count: 0 },
          { lowerBound: .4, upperBound: .6, count: 0 }, { lowerBound: .6, upperBound: .8, count: 1, meanProbability: .64, observedUpRate: 1, calibrationError: .36 },
          { lowerBound: .8, upperBound: 1, count: 0 }
        ],
        selectionMetrics: [
          { limit: 1, maturedRunCount: 1, sampleCount: 1, hitRate: 1, averageNetReturn: .04, admittedPoolAverageReturn: .01, averageExcessVsAdmittedPool: .03 },
          { limit: 3, maturedRunCount: 1, sampleCount: 1, hitRate: 1, averageNetReturn: .04, admittedPoolAverageReturn: .01, averageExcessVsAdmittedPool: .03 },
          { limit: 5, maturedRunCount: 1, sampleCount: 1, hitRate: 1, averageNetReturn: .04, admittedPoolAverageReturn: .01, averageExcessVsAdmittedPool: .03 }
        ],
        windows: [30, 90, 180].map(windowDays => ({ windowDays, maturedRunCount: 1, probabilitySampleCount: 1, finalCount: 1, finalHitRate: 1, finalAverageNetReturn: .04, brierSkillScore: .03 })),
        sectorPerformance: [],
        rankingChallenger: { status: 'SHADOW_EVALUATING', sampleCount: 42, dateGroupCount: 9,
          developmentDateCount: 5, validationDateCount: 2, lockedDateCount: 2,
          pairCount: 116, rankIc: .18, pairwiseAccuracy: .59,
          topKAverageReturn: .034, topKExcessReturn: .012,
          method: 'DATE_GROUPED_PAIRWISE_LOGISTIC', conclusion: '排序挑战者继续影子验收。' },
        modelRace: { status: 'EVIDENCE_ACCUMULATING', sampleCount: 1, minimumPromotionSamples: 30, conclusion: '继续影子运行。', candidates: [] },
        recentOutcomes: [{ runId: 9, instrumentCode: '600001.SH', asOfDate: '2026-08-14', finalRank: 1, calibratedProbability: .64, actualNetReturn: .04, actualDirection: 'UP', sectorNames: ['人工智能'] }], warnings: []
      });
    }
    if (path === '/api/strategy/stock-account') {
      return apiResponse({ positions: [{ instrumentCode: '600001.SH' }] });
    }
    return apiResponse({
      run: { id: 9, businessDate: '2026-08-14', status: 'SUCCEEDED', budget: 6000, qualityStatus: 'FRESH_PRIMARY', finalCount: 1 },
      report: {
        joint_training: { trainingUniverseCount: 1200, universeCount: 1192, displayUniverseCount: 183, featureCount: 42, industryCoverage: 0, rankingTarget: 'MARKET_RESIDUAL', evidenceKind: 'RETROSPECTIVE', pooledBrierScore: .2497, baselineBrierScore: .25, rankIc: .057, directionEvaluation: { accuracy: .51, balancedAccuracy: .5, brierScore: .25, predictedUpRate: 0, dayCount: 60, sampleCount: 6000, eligible: false, reason: '历史对照', highConfidence: { coverage: 0, accuracy: null }, comparisons: {} } },
        as_of_date: '2026-08-14', source_family: 'TONGHUASHUN', quality_status: 'FRESH_PRIMARY',
        constituent_source_families: ['TONGHUASHUN'], constituent_quality_status: 'COMPLETE',
        retrieved_at: '2026-08-14T15:38:00', budget: 6000, duration_ms: 81233, warnings: [],
        funnel: { raw_constituent_count: 139, scope_excluded_count: 31, star_market_excluded_count: 25, beijing_market_excluded_count: 6, unsupported_scope_excluded_count: 0, constituent_count: 108, admitted_count: 42, quantified_count: 42, deep_review_count: 15, final_count: 1 },
        sectors: [{ code: '881125', name: '人工智能', category: 'INDUSTRY', source_rank: 1, change_pct: 2.4, main_net_inflow: 980000000, expected_constituent_count: 52, resolved_constituent_count: 52, constituent_source_family: 'TONGHUASHUN', constituent_quality_status: 'COMPLETE', constituent_coverage: 1 }],
        candidates: [{ code: '600001', market: 'SH', name: '样本股份', price: 12.34, lot_cost: 1239, admitted: true, rejection_reasons: [], sector_names: ['人工智能'], factors: { relative_momentum_20: .12, momentum_60: .2, trend_consistency: .65, liquidity: 21.4, volatility_20: .03, drawdown_60: -.09 }, lightweight_score: 0.72, lightweight_rank: 1 }],
        deep_evidence: [{ code: '600001', qualified: true, conclusion: 'ROBUST', calibrated_probability: 0.64, probability_lower_bound: 0.55, brier_skill_score: 0.12, locked_accuracy: 0.58, locked_log_loss: 0.63, risk_adjusted_return: 0.71, max_drawdown: -0.12, stability_score: 0.81, health_status: 'HEALTHY', deep_score: 0.78, relative_rank: 1, research_tier: 'ACTIONABLE', evidence: ['锁定样本优于基准'], risks: ['概率不是确定收益'] }],
        relative_candidates: [{ code: '600001', qualified: true, conclusion: 'ROBUST', calibrated_probability: 0.64, probability_lower_bound: 0.55, brier_skill_score: 0.12, locked_accuracy: 0.58, locked_log_loss: 0.63, risk_adjusted_return: 0.71, max_drawdown: -0.12, stability_score: 0.81, backtest_audit_status: 'PASS', health_status: 'HEALTHY', relative_score: 0.78, relative_rank: 1, research_tier: 'ACTIONABLE', evidence: ['锁定样本优于基准'], risks: ['概率不是确定收益'] }],
        final_candidates: [{ code: '600001', qualified: true, conclusion: 'ROBUST', calibrated_probability: 0.64, probability_lower_bound: 0.55, brier_skill_score: 0.12, locked_accuracy: 0.58, locked_log_loss: 0.63, risk_adjusted_return: 0.71, max_drawdown: -0.12, stability_score: 0.81, backtest_audit_status: 'PASS', backtest_entry_date_agreement_rate: 1, backtest_return_delta: .0002, health_status: 'HEALTHY', deep_score: 0.78, final_rank: 1, evidence: ['锁定样本优于基准'], risks: ['概率不是确定收益'] }]
      }
    });
  }));

  render(<StockDiscoveryPanel addToast={vi.fn()} setMessage={vi.fn()} onOpenResearch={onOpenResearch}
    marketContext={marketContext} />);

  expect(await screen.findByRole('heading', { name: /样本股份/ })).toBeInTheDocument();
  expect(screen.getAllByText('64.0%').length).toBeGreaterThanOrEqual(1);
  expect(screen.getByText('锁定样本优于基准')).not.toBeVisible();
  await userEvent.click(screen.getByText('查看预测、排序证据与风险'));
  expect(screen.getByText('锁定样本优于基准')).toBeVisible();
  expect(screen.getByRole('heading', { name: '相对优势 Top 5' })).toBeInTheDocument();
  expect(screen.getByText('严格可行动 1')).toBeInTheDocument();
  expect(screen.getByText('严格通过')).toBeInTheDocument();
  expect(screen.getByText('双引擎一致')).toBeInTheDocument();
  expect(await screen.findByText('真实持有')).toBeInTheDocument();
  expect(screen.queryByRole('img', { name: /深度候选风险收益分布/ })).not.toBeInTheDocument();
  expect(screen.queryByRole('region', { name: '次日预测真实验证' })).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: /候选股票/ })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByRole('button', { name: '短期强势' })).toBeDisabled();
  await userEvent.click(screen.getByRole('button', { name: /研究诊断/ }));
  expect(screen.queryByRole('region', { name: '稳健趋势名单' })).not.toBeInTheDocument();
  expect(screen.getByRole('img', { name: /深度候选风险收益分布/ })).toBeInTheDocument();
  expect(screen.getByRole('table', { name: '相对候选因子对比' })).toBeInTheDocument();
  expect(screen.getByText('38.9% 保留')).toBeInTheDocument();
  expect(screen.getByText('同花顺行业榜')).toBeInTheDocument();
  expect(screen.getByText(/最新任务日期 2026-08-17/)).toBeInTheDocument();
  expect(screen.getByText(/当前展示 2026-08-14 的已完成研究/)).toBeInTheDocument();
  expect(screen.getByRole('region', { name: '联合训练与预测目标' })).toBeInTheDocument();
  expect(screen.getByText(/预测上涨占比 0.0%/)).toBeInTheDocument();
  expect(screen.getByText(/训练池 1200 只 · 展示候选 183 只/)).toBeInTheDocument();
  expect(screen.getByText(/当前为历史回归对照/)).toBeInTheDocument();
  expect(screen.getByText('净流入降序')).toBeInTheDocument();
  expect(screen.getByText('同花顺成分')).toBeInTheDocument();
  expect(screen.getByText('权限范围剔除 31 只')).toBeInTheDocument();
  expect(screen.getByText('成分覆盖 52 / 52')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: /候选股票/ }));
  await userEvent.click(screen.getByText('市场背景 · 修复正在扩散'));
  expect(screen.getByText('来自市场转折雷达')).toBeVisible();
  expect(screen.getByText('修复正在扩散')).toBeInTheDocument();
  expect(screen.getByText('创新药 · 贵金属')).toBeInTheDocument();
  expect(screen.getByText('均衡试错')).toBeInTheDocument();
  expect(screen.getByText('只等回撤确认')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: /预测复盘/ }));
  expect(screen.getByRole('region', { name: '次日预测真实验证' })).toBeInTheDocument();
  expect(screen.queryByRole('heading', { name: '真实预测验收台' })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '5 日持有期' }));
  expect(await screen.findByRole('heading', { name: '真实预测验收台' })).toBeInTheDocument();
  expect(screen.getByRole('img', { name: /股票发现真实概率校准图/ })).toBeInTheDocument();
  expect(screen.getByText('真实样本尚少，继续积累，不提前宣称优势。')).toBeInTheDocument();
  expect(screen.getByText('PAIRWISE 排序挑战者')).toBeInTheDocument();
  expect(screen.getByText('Rank IC')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /^(刷新|运行|选股)/ })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: /候选股票/ }));
  await userEvent.click(screen.getByRole('button', { name: '进入单股完整研究' }));
  expect(onOpenResearch).toHaveBeenCalledWith('600001');
});

test('shows delivered transport separately from a failed business calculation', async () => {
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    if (String(input) === '/api/quant/stock-discoveries/status') {
      return apiResponse({
        status: 'FAILED', businessStatus: 'FAILED', deliveryStatus: 'DELIVERED',
        retryPending: true, errorMessage: '所有热门板块数据源不可用',
        nextScheduledAt: '2026-08-17T15:30:00+08:00'
      });
    }
    return apiResponse({ status: 'EMPTY' });
  }));

  render(<StockDiscoveryPanel addToast={vi.fn()} setMessage={vi.fn()} />);

  expect(await screen.findByText('正式任务失败')).toBeInTheDocument();
  expect(screen.getByText('任务已送达')).toBeInTheDocument();
  expect(screen.getByText('所有热门板块数据源不可用')).toBeInTheDocument();
  expect(screen.getByText(/系统会自动重试/)).toBeInTheDocument();
  expect(screen.getByText('2026-08-17 15:30（上海时间）')).toHaveAttribute('datetime', '2026-08-17T15:30:00+08:00');
});

const failedBatch = {
  status: 'FAILED', businessStatus: 'FAILED', deliveryStatus: 'DELIVERED' as const,
  runId: 7, businessDate: '2026-12-28', attemptCount: 3, retryPending: false,
  errorMessage: '执行超过恢复时限', nextScheduledAt: '2026-12-29T15:30+08:00'
};
const archive = {
  status: 'AVAILABLE', asOfDate: '2026-12-28', retrievedAt: '2026-12-28T18:23:33.427353',
  policyVersion: 'v1', budget: 6000, quantifiedCount: 316, deepReviewCount: 15, finalCount: 0
};
const priorReport = {
  as_of_date: '2026-12-25', retrieved_at: '2026-12-25T19:20:58', quality_status: 'FRESH_PRIMARY',
  budget: 6000, warnings: [], candidates: [], deep_evidence: [], final_candidates: [], sectors: [],
  funnel: { constituent_count: 0, admitted_count: 0, quantified_count: 0, deep_review_count: 0, final_count: 0 }
};

test('keeps the prior successful date and a failed task separate from its zero-selection archive', async () => {
  const setMessage = vi.fn();
  const requests: string[] = [];
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const path = String(input);
    requests.push(path);
    if (path.endsWith('/status')) {
      return apiResponse(failedBatch);
    }
    if (path.endsWith('/latest')) {
      return apiResponse({ report: priorReport });
    }
    if (path.endsWith('/runs/7/archive-summary')) {
      return apiResponse(archive);
    }
    return apiResponse({ positions: [] });
  }));
  render(<StockDiscoveryPanel addToast={vi.fn()} setMessage={setMessage} />);
  const notice = await screen.findByRole('region', { name: '最新批次执行记录' });
  expect(await within(notice).findByText('316')).toBeVisible();
  expect(notice).toHaveTextContent('已尝试 3 次');
  expect(notice).toHaveTextContent('本批次不再自动重试');
  expect(notice).toHaveTextContent('执行超过恢复时限');
  expect(notice).toHaveTextContent('存档入选 0 只');
  expect(notice).toHaveTextContent('仅供核对，未计入正式结果');
  expect(screen.getByText(/当前展示 2026-12-25 的已完成研究/)).toBeVisible();
  expect(screen.queryByText('主数据源新鲜')).not.toBeInTheDocument();
  expect(setMessage).toHaveBeenCalledWith('最新任务失败，已完成报告 2026-12-25');
  await userEvent.click(screen.getByRole('button', { name: /研究诊断/ }));
  expect(within(notice).getByText('316')).toBeVisible();
  expect(requests.filter(path => path.endsWith('/archive-summary'))).toHaveLength(1);
});

test.each([
  [{ ...archive, status: 'MISSING' }, '尚未找到当日研究存档'],
  [{ ...archive, status: 'INVALID' }, '存档内容未通过校验'],
  [{ ...archive, status: 'MISMATCH' }, '未引用数量'],
  [{ ...archive, asOfDate: '2026-12-25' }, '未引用数量'],
  [{ ...archive, deepReviewCount: 317 }, '无法确认数量'],
  [{ ...archive, finalCount: undefined }, '无法确认数量']
] as const)('does not turn missing or mismatched archive data into zero (%s)', async (value, expected) => {
  vi.stubGlobal('fetch', vi.fn(async () => apiResponse(value)));
  render(<StockDiscoveryFailure status={failedBatch} />);
  expect(await screen.findByText(new RegExp(expected))).toBeVisible();
  expect(screen.queryByText(/存档入选/)).not.toBeInTheDocument();
});

test('a temporary status outage does not hide the last report or its training warning', async () => {
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    if (String(input).endsWith('/status')) {
      throw new Error('offline');
    }
    if (String(input).endsWith('/latest')) {
      return apiResponse({ report: { ...priorReport, discovery_audit: { training_pool_status: 'BUSY' } } });
    }
    return apiResponse({ positions: [] });
  }));
  render(<StockDiscoveryPanel addToast={vi.fn()} setMessage={vi.fn()} />);
  expect(await screen.findByText(/最新任务状态暂时无法读取/)).toBeVisible();
  expect(screen.getByText(/未使用联合训练，保留原选股排序/)).toBeVisible();
  expect(screen.getByText(/当前展示 2026-12-25/)).toBeVisible();
});

test('a missing archive can arrive on a later poll and a new run drops the old counts', async () => {
  const fetch = vi.fn()
    .mockResolvedValueOnce(apiResponse({ status: 'MISSING', asOfDate: '2026-12-28' }))
    .mockResolvedValueOnce(apiResponse(archive))
    .mockRejectedValueOnce(new Error('offline'));
  vi.stubGlobal('fetch', fetch);
  const { rerender } = render(<StockDiscoveryFailure status={failedBatch} />);
  expect(await screen.findByText(/尚未找到当日研究存档/)).toBeVisible();
  rerender(<StockDiscoveryFailure status={{ ...failedBatch }} />);
  expect(await screen.findByText('316')).toBeVisible();
  rerender(<StockDiscoveryFailure status={{ ...failedBatch }} />);
  expect(fetch).toHaveBeenCalledTimes(2);
  rerender(<StockDiscoveryFailure status={{ ...failedBatch, businessDate: '2026-12-29', runId: 8 }} />);
  expect(await screen.findByText(/研究存档暂时无法读取/)).toBeVisible();
  expect(screen.queryByText('316')).not.toBeInTheDocument();
  expect(fetch.mock.calls[2][0]).toBe('/api/quant/stock-discoveries/runs/8/archive-summary');
});
test('keeps historical review accessible when the current discovery batch is unavailable', async () => {
  const requests: string[] = [];
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const path = String(input);
    requests.push(path);
    if (path.startsWith('/api/quant/next-session-predictions?')) {
      return apiResponse([]);
    }
    if (path === '/api/strategy/stock-account') {
      return apiResponse({ positions: [] });
    }
    return apiResponse({ status: 'EMPTY' });
  }));
  render(<StockDiscoveryPanel addToast={vi.fn()} setMessage={vi.fn()} />);
  await userEvent.click(screen.getByRole('button', { name: /预测复盘/ }));
  expect(await screen.findByText(/尚无新协议的前瞻记录/)).toBeInTheDocument();
  expect(requests.some(path => path.startsWith('/api/quant/next-session-predictions?'))).toBe(true);
});

test('starts with the strength pool and keeps diagnostics out of the daily list', async () => {
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const path = String(input);
    if (path === '/api/quant/stock-discoveries/latest') {
      return apiResponse({ report: {
        as_of_date: '2026-09-30', retrieved_at: '2026-09-30T16:00:00', source_family: 'TONGHUASHUN',
        quality_status: 'FRESH_PRIMARY', budget: 6000, duration_ms: 1000, warnings: ['异动来源覆盖不完整'],
        candidates: [], deep_evidence: [], final_candidates: [], stable_candidates: [], sectors: [],
        funnel: { constituent_count: 0, admitted_count: 0, quantified_count: 0, deep_review_count: 0, final_count: 0 },
        strength_watchlist: [{ code: '605058', name: '澳弘电子', sources: ['LIMIT_UP'], rejection_reasons: [],
          assessment: { status: 'INSUFFICIENT_DATA', sample_count: 3, execution_status: 'UNVERIFIED' } }],
      } });
    }
    if (path === '/api/strategy/stock-account') {
      return apiResponse({ positions: [] });
    }
    return apiResponse({ status: 'EMPTY' });
  }));
  render(<StockDiscoveryPanel addToast={vi.fn()} setMessage={vi.fn()} onOpenResearch={vi.fn()} />);
  expect(await screen.findByRole('button', { name: '澳弘电子 605058' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '短期强势' })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.queryByRole('region', { name: '研究诊断内容' })).not.toBeInTheDocument();
  expect(screen.getByText(/本轮暂无通过原交易周期门禁/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '稳健趋势' }));
  expect(screen.queryByRole('button', { name: '澳弘电子 605058' })).not.toBeInTheDocument();
  expect(screen.getByText('深度样本暂不可用')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '短期强势' }));
  expect(screen.getByRole('button', { name: '澳弘电子 605058' })).toBeInTheDocument();
});
