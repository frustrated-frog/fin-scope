import { apiResponse } from '../../test/apiEnvelope';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import { NextSessionForecast, NextSessionOutcomeHistory } from './NextSessionForecast';

const prediction = {
  status: 'READY' as const, asOfDate: '2026-09-04', targetDate: '2026-09-07', generatedAt: '2026-09-04T16:00:00',
  label: 'NEXT_CLOSE_RETURN', lastClose: 10, upProbability: .65, expectedReturn: .01,
  lowerReturn: -.02, upperReturn: .03, decision: 'UP' as const, modelVersion: 'next-session-rolling-v1',
  dataFingerprint: 'a'.repeat(64), trainingThrough: '2026-06-01', calibrationThrough: '2026-09-04',
  trainingSampleCount: 504, calibrationSampleCount: 60, validationSampleCount: 60,
  brierScore: .22, baselineBrierScore: .25, accuracy: .6, intervalCoverage: .8, warnings: [],
};

test('shows explicit target and close-to-close evidence without claiming trading profit', () => {
  render(<NextSessionForecast prediction={prediction} />);
  expect(screen.getByText('2026-09-07')).toBeInTheDocument();
  expect(screen.getByText('65.0%')).toBeInTheDocument();
  expect(screen.getByText(/收盘相对/)).toBeInTheDocument();
  expect(screen.getByText(/不等于可成交收益/)).toBeInTheDocument();
});

test('does not manufacture probabilities for missing or stale evidence', () => {
  render(<NextSessionForecast prediction={{ ...prediction, status: 'STALE_DATA', upProbability: undefined,
    expectedReturn: undefined, lowerReturn: undefined, upperReturn: undefined }} />);
  expect(screen.getByText('行情已过期')).toBeInTheDocument();
  expect(screen.queryByText('65.0%')).not.toBeInTheDocument();
});

test('keeps joint shadow probabilities separate and never calls ranking a probability', () => {
  const jointModel = {
    modelVersion: 'joint-v1', selectedClassifier: 'LIGHTGBM', applied: false,
    classificationEligible: false, rankingEligible: true, featureCount: 38, universeCount: 183,
    trainingSampleCount: 20000, validationSampleCount: 10000, validationDayCount: 60,
    testStart: '2026-06-10', testEnd: '2026-09-04', selectionBrierScore: .24, selectionRankIc: .02,
    pooledBrierScore: .24, baselineBrierScore: .25, logisticBrierScore: .245, accuracy: .55,
    intervalCoverage: .8, regressionMse: .001, baselineRegressionMse: .002, rankIc: .03,
    top5Return: .002, top5PoolExcess: .001, top5MomentumExcess: .001, rankingScore: 1.2,
    rankingPercentile: .9, stockValidationCount: 60, stockBrierScore: .26, stockBaselineBrierScore: .25,
    upProbability: .7, expectedReturn: .01, reason: '该股概率尚未优于原模型',
  };
  render(<NextSessionForecast prediction={{ ...prediction, jointModel }} />);
  expect(screen.getByText('65.0%')).toBeInTheDocument();
  expect(screen.getByText('联合模型对照 · 当前保留原预测')).toBeInTheDocument();
  expect(screen.getByText(/90.0%（越高越靠前，非上涨概率）/)).toBeInTheDocument();
  expect(screen.getByText(/对照上涨概率 70.0%/)).toBeInTheDocument();
  expect(screen.getByText(/Top 5 次日平均涨跌 \+0.200%/)).toBeInTheDocument();
  expect(screen.getByText(/超过同日股票池 \+0.100 个百分点/)).toBeInTheDocument();
});

test('separates full direction accuracy from high-confidence coverage', () => {
  const directionEvaluation = {
    accuracy: .54, balancedAccuracy: .51, brierScore: .24, dayCount: 60, sampleCount: 6000,
    highConfidence: { coverage: .2, accuracy: .7 }, eligible: false,
    reason: '尚未同时优于基准', comparisons: { PRIOR: {accuracy: .55, brierScore: .245,
      accuracyDifferenceLower: -.04, accuracyDifferenceUpper: .02, brierDifferenceLower: -.01, brierDifferenceUpper: .003} },
  };
  render(<NextSessionForecast prediction={{...prediction, directionEvaluation}} />);
  expect(screen.getByText(/平衡准确率 51.0%/)).toBeInTheDocument();
  expect(screen.getByText(/覆盖 20.0%.*命中 70.0%/)).toBeInTheDocument();
  expect(screen.getByText(/60 个交易日.*6000 个股票样本/)).toBeInTheDocument();
});

test('shows calibration decision collapse separately from continuous score discrimination', () => {
  const directionEvaluation = {
    accuracy: .51, balancedAccuracy: .5, brierScore: .25, dayCount: 60, sampleCount: 6000,
    highConfidence: { coverage: 0, accuracy: null }, eligible: false, reason: '对照', comparisons: {},
    predictedUpRate: 0, auc: .53, crossSectionAuc: .52, crossSectionAucDayCount: 60,
    calibrationAudit: { raw: { accuracy: .52, balancedAccuracy: .52, brierScore: .2495, predictedUpRate: .5, auc: .53 },
      parameters: { slope: .1383, intercept: -.0342 }, trainingThrough: '2026-01-01',
      calibrationStart: '2026-03-01', calibrationThrough: '2026-06-01' },
  };
  render(<NextSessionForecast prediction={{ ...prediction, directionEvaluation }} />);
  expect(screen.getByText(/预测上涨占比 0.0%/)).toBeInTheDocument();
  expect(screen.getByText(/总体 AUC 0.530.*同日 AUC 0.520/)).toBeInTheDocument();
  expect(screen.getByText(/校准前：方向准确率 52.0%.*预测上涨占比 50.0%/)).toBeInTheDocument();
  expect(screen.getByText(/斜率 0.1383/)).toBeInTheDocument();
});

test('shows independent local selection and calibration boundaries', () => {
  render(<NextSessionForecast prediction={{ ...prediction, directionEvaluation: {
    accuracy: .54, balancedAccuracy: .51, brierScore: .24, dayCount: 60, sampleCount: 60,
    highConfidence: { coverage: .2, accuracy: .7 }, eligible: false, reason: '观察', comparisons: {},
    trainingSelection: { modelVersion: 'local-prediction-v3', selected: 'LOGISTIC',
      selectionStart: '2026-03-01', selectionThrough: '2026-04-15', calibrationFitThrough: '2026-05-30',
      calibrationCheckStart: '2026-06-01', calibrationCheckThrough: '2026-07-15', calibrationApplied: false,
      candidates: { LOGISTIC: { accuracy: .6, brier: .24, balancedAccuracy: .58 } } },
  } }} />);
  expect(screen.getByText('本地模型选择与独立校准检查')).toBeInTheDocument();
  expect(screen.getByText(/独立检查未支持校准，保留原始概率/)).toBeInTheDocument();
  expect(screen.getByText(/校准拟合截至 2026-05-30/)).toBeInTheDocument();
});

test('shows paired v4 evidence without turning a small improvement into a validated claim', () => {
  render(<NextSessionForecast prediction={{ ...prediction, status: 'WATCH', directionEvaluation: {
    accuracy: .5191, balancedAccuracy: .5152, brierScore: .2526, dayCount: 60, sampleCount: 60,
    highConfidence: { coverage: .15, accuracy: .52 }, eligible: false, reason: '观察',
    comparisons: { LOCAL_V3: { accuracy: .5095, brierScore: .2598, accuracyDifferenceLower: -.004,
      accuracyDifferenceUpper: .023, brierDifferenceLower: -.01, brierDifferenceUpper: -.005 } },
    trainingSelection: { modelVersion: 'local-prediction-v3', selected: 'LOGISTIC',
      selectionStart: '2026-03-01', selectionThrough: '2026-04-15', calibrationFitThrough: '2026-05-30',
      calibrationCheckStart: '2026-06-01', calibrationCheckThrough: '2026-07-15', calibrationApplied: false,
      candidates: {}, enhancement: { modelVersion: 'next-session-ensemble-v4', method: 'FIXED_EQUAL_BLEND',
        recentWeight: .5, featureCodes: ['SCALED_RETURN_1'], halfLifeSessions: 126,
        recentTrainingThrough: '2026-09-04', recentTrainingCount: 504, incumbentTrainingThrough: '2026-04-01',
        returnModel: 'LOCAL_V3', rule: '固定等权', incumbentProbability: .62, recentProbability: .68 } },
  } }} />);
  const evidence = screen.getByLabelText('近期模型与原版对照');
  expect(within(evidence).getByText(/已学习至 2026-09-04/)).toBeInTheDocument();
  expect(within(evidence).getByText('62.0%')).toBeInTheDocument();
  expect(within(evidence).getByText('68.0%')).toBeInTheDocument();
  const table = within(evidence).getByRole('table');
  expect(within(table).getByText('50.9%')).toBeInTheDocument();
  expect(within(table).getByText('51.9%')).toBeInTheDocument();
  expect(within(evidence).getByText('优势尚未通过完整验证，当前仅供观察。')).toBeInTheDocument();
  expect(screen.getByText('查看完整验证与模型明细').parentElement).not.toHaveAttribute('open');
});


test('paginates the frozen ledger and resets the page when filtering status', async () => {
  const records = Array.from({ length: 10 }, (_, index) => ({
    id: index, instrumentCode: `60000${index}.SH`, prediction,
    status: index === 9 ? 'MATURED' : 'PENDING', actualReturn: index === 9 ? -.02 : undefined,
    correct: index === 9 ? false : undefined, intervalCovered: index === 9 ? true : undefined,
  }));
  vi.stubGlobal('fetch', vi.fn(async (url: string) => apiResponse(url.includes('/validation') ? { recordCount: 200, groups: [] } : records)));
  render(<NextSessionOutcomeHistory />);
  const ledger = await screen.findByRole('region', { name: '冻结预测明细' });
  expect(within(ledger).getByText('600000.SH')).toBeInTheDocument();
  expect(within(ledger).queryByText('600009.SH')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '下一页' }));
  expect(within(ledger).getByText('600009.SH')).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('验证状态'), { target: { value: 'MATURED' } });
  expect(screen.getByText('1 条记录 · 第 1 / 1 页')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '上一页' })).toBeDisabled();
  expect(within(ledger).getByText('方向未中')).toBeInTheDocument();
  expect(await screen.findByText(/全历史冻结账本共 200 条/)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('验证状态'), { target: { value: 'UNAVAILABLE' } });
  expect(screen.getByText(/最近记录中没有该状态/)).toBeInTheDocument();
});
