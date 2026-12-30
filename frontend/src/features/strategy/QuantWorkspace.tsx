import { FormEvent, useEffect, useMemo, useState } from 'react';
import { api } from '../../shared/api/client';
import type { StockDiscoveryMarketContext } from '../../shared/types/marketContext';
import { DatasetArchive } from './PaperArchive';
import { PaperCodingJobs } from './PaperCodingJobs';
import { ClassicLibrary } from './ClassicStrategies';
import { lifecycleLabel, PaperLab, usePaperCatalog, type PaperVersion, type PaperSeed } from './PaperLab';
import { LearningWorkbench } from './LearningWorkbench';
import { CapitalStudy } from './CapitalStudy';
import { StrategyBasket } from './StrategyBasket';
import { FinancialStatistics } from './FinancialStatistics';
import { ResearchBrief } from './ResearchBrief';
import { AutonomousStudies } from './AutonomousStudies';
import { QuantHome } from './QuantHome';
import './QuantDesk.css';
import { ExecutionWorkbench } from './ExecutionWorkbench';
import { RecordWorkbench } from './RecordWorkbench';
import { listedBacktest } from './deskPerformance';
import type { ResearchRecord } from './researchRecords';
import { ResearchMap } from './ResearchMap';
import { ResearchHeader } from './ResearchHeader';
import { FactorWorkbench } from './FactorWorkbench';
import { definitionKey } from './factorDirectory';
import { ResearchDatasetWizard } from './ResearchDatasetWizard';
import { SingleStockForecastPanel } from './SingleStockForecastPanel';
import { StockDiscoveryPanel } from './StockDiscoveryPanel';
import { OvernightStrategyPanel } from './OvernightStrategyPanel';
import { QuantDataset, QuantDatasetQuality, QuantExperiment, FactorDiagnosticReport, QuantResearchEntryIntent, QuantStrategyDraft, QuantStrategySpec, QuantStrategyVersion, ResearchDraft, ResearchFactorDefinition } from './quantTypes';

import { PortfolioPlan } from './PortfolioPlan';
import { PortfolioRiskDesk } from './PortfolioRiskDesk';

import { FinancialResearch, initialPanelQuery } from './FinancialResearch';
import { DailyMatrix } from './DailyMatrix';
import { DailyAnalytics } from './DailyAnalytics';
import { StockTerminal } from './StockTerminal';

import { CapitalWorkspace } from './CapitalWorkspace';
import { DeskStudy, studyTitles, type DeskMode } from './DeskStudy';
import { OpportunityTerminal } from './OpportunityTerminal';
import {AccountRanking} from './AccountRanking';
import { InvestmentDesk, StudyClassroom, investmentTitles } from './InvestmentDesk';

import { PersonalResearch } from './PersonalResearch';
import { AlphaResearch } from './AlphaResearch';
import { useAlphaCatalog } from './alphaCatalog';
import { AlphaAccountDetail } from './AlphaAccountDetail';
import { MinuteExecution } from './MinuteExecution';
import { LongHorizon } from './LongHorizon';
import { ForwardExcess } from './ForwardExcess';

type Pane = 'longHorizon' | 'minuteExecution' | 'personalResearch' | 'alphaResearch' | 'researchPanel' | 'dailyMatrix' | 'portfolioPlan' | DeskMode | keyof typeof investmentTitles | 'classroom' | 'instrument' | 'portfolioRisk' | 'overview' | 'studies' | 'capital' | 'basket' | 'statistics' | 'learning' | 'discovery' | 'overnight' | 'forecast' | 'laboratory' | 'catalog' | 'factors' | 'experiments' | 'intraday' | 'dailyResult' | 'paper';
const sections: { pane: Pane; label: string; children: [Pane, string][] }[] = [
  { pane: 'overview', label: '研究总览', children: [] },
  { pane: 'instrument', label: '市场与个股', children: [['instrument','个股行情'], ['market','历史市场'], ['dailyMatrix','日频截面'], ['researchPanel','股票池研究'], ['discovery', '股票发现'], ['overnight', '尾盘与盘后'], ['forecast', '单股预测']] },
  { pane: 'catalog', label: '策略与因子', children: [] },
  { pane: 'experiments', label: '回测实验', children: [['experiments','实验列表'],['longHorizon','跨年检验'],['alphaResearch','每日 AI 策略'],['personalResearch','个人研究'],['capacity','投资容量'],['attribution','收益归因']] },
  { pane: 'portfolioRisk', label: '组合与风险', children: [['portfolioRisk','持仓风险'], ['portfolioPlan','组合方案'], ['basket', '策略组合'], ['capital', '仓位管理'], ['allocation','动态调仓'], ['master','多策略资本'], ['riskModel','因子压力'], ['statistics', '金融统计']] },
  { pane: 'paper', label: '模拟执行', children: [['paper','账户运行'],['minuteExecution','盘中验收'],['opportunities','投资机会与持仓'],['execution','执行与流动性']] },
  { pane: 'learning', label: '学习与成果', children: [['learning', '量化学习'], ['studies', '自主研究成果'], ['classroom','情景研究课堂']] },
];
const studyViews: Record<string,string> = {factorStats:'因子表现',walk:'滚动验证',grid:'参数实验',risk:'风险暴露',analysis:'收益归因',research:'总览',comparison:'同数据对照',portfolio:'组合与交易',evidence:'研究依据'};
type Toast = (message: string, type?: 'success' | 'error' | 'info') => void;
const statusText: Record<string, string> = { EMPTY: '等待数据', QUALITY_PENDING: '等待质量门禁', BLOCKED: '质量阻断', READY: '质量通过', QUEUED: '排队中', RUNNING: '计算中', SUCCEEDED: '已完成', FAILED: '失败' };

function percent(value: number) { return `${(value * 100).toFixed(2)}%`; }
function parseSpec(value: QuantStrategyVersion): QuantStrategySpec | null {
  try { return JSON.parse(value.specJson) as QuantStrategySpec; } catch { return null; }
}

export function QuantWorkspace({ addToast, setMessage, entryIntent, onEntryIntentConsumed, marketContext }: {
  addToast: Toast;
  setMessage: (message: string) => void;
  entryIntent?: QuantResearchEntryIntent;
  onEntryIntentConsumed?: () => void;
  marketContext?: StockDiscoveryMarketContext;
}) {
  const [pane, setPane] = useState<Pane>(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.has('study') || window.location.hash === '#quant-learning') {
      return 'learning';
    }
    if (params.has('factorDesk')) {
      return 'factors';
    }
    if (params.has('dailyExperiment')) {
      return 'dailyResult';
    }
    if (params.has('account') || params.has('alphaAccount') || params.has('a03Pair')) {
      return 'paper';
    }
    if (Object.keys(studyViews).some(key => params.has(key))) {
      return 'intraday';
    }
    if (params.has('strategyBasket')) {
      return 'basket';
    }
    if (params.has('capitalLab')) {
      return 'capital';
    }
    if (params.has('financialStatistics')) {
      return 'statistics';
    }
    if (params.has('quantStudy') || params.has('quantCenter')) {
      return 'studies';
    }
    const tab = params.get('quantTab');
    if (tab === 'factors' || tab === 'signals') {
      return tab;
    }
    return sections.flatMap(section => [section.pane, ...section.children.map(([id]) => id)]).find(id => id === tab) ?? 'overview';
  });
  const params = new URLSearchParams(window.location.search);
  const [panelQuery, setPanelQuery] = useState(() => initialPanelQuery());
  const [matrixDay, setMatrixDay] = useState('');
  const studyKey = Object.keys(studyViews).find(key=>params.has(key)) ?? 'research';
  const [initialAnalysis, setInitialAnalysis] = useState(studyViews[studyKey]);
  const [paperSeed,setPaperSeed] = useState<PaperSeed>();
  const [paperId, setPaperId] = useState<number | undefined>(()=>Number(params.get('account') ?? params.get(studyKey)) || undefined);
  const [paperDay, setPaperDay] = useState<string | undefined>(() => params.get('accountDay') ?? undefined);
  const [deskRecord, setDeskRecord] = useState<string | undefined>(() => {
    const daily = params.get('dailyExperiment') || params.get('dailyFrom');
    const version = params.get('factorFrom') || paperId;
    return params.get('record') ?? (daily ? 'daily-' + daily : version ? 'paper-' + version : undefined);
  });
  const paperCatalog = usePaperCatalog();
  const alphaCatalog = useAlphaCatalog();
  const [alphaId, setAlphaId] = useState<string | undefined>(() => params.get('alphaAccount') ?? (params.has('a03Pair') ? 'A03/managed' : undefined));
  const alphaAccount = alphaCatalog.accounts.find(a=>a.id===alphaId);
  const alphaVersion = alphaCatalog.versions.find(v=>v.id===alphaAccount?.strategy);
  function showAlphaAccount(id?:string, day?:string) {
    setAlphaId(id);
    setPaperId(undefined);
    setPaperDay(day);
    setDeskRecord(id ? 'alpha-'+id.split('/')[0] : undefined);
    setPane('paper');
  }
  const [comparison, setComparison] = useState<PaperVersion>();
  function showPaperVersion(id: number, view = '总览') {
    setDeskRecord('paper-' + id);
    setInitialAnalysis(view);
    paperCatalog.refresh();
    setComparison(undefined);
    setPaperId(id);
    setPaperSeed(undefined);
    setPane('intraday');
  }
  function openPaper(seed: PaperSeed, base?: PaperVersion) {
    setInitialAnalysis('总览');
    setComparison(base);
    setPaperId(undefined);
    setPaperSeed(seed);
    setPane('intraday');
  }
  function showAccount(id: number, day?: string) {
    setAlphaId(undefined);
    setDeskRecord('paper-' + id);
    setPaperDay(day);
    setPaperId(id);
    setPane('paper');
  }
  const [symbol,setSymbol]=useState(params.get('symbol')??'');
  const [forecastCode, setForecastCode] = useState<string>();
  const [datasets, setDatasets] = useState<QuantDataset[]>([]);
  const [definitionsError,setDefinitionsError] = useState('');
  const [researchFactors, setResearchFactors] = useState<ResearchFactorDefinition[]>([]);
  const [datasetQuality, setDatasetQuality] = useState<QuantDatasetQuality>();
  const [factorKey,setFactorKey] = useState(params.get('factorDesk') || '');
  const [factorFrom,setFactorFrom] = useState(Number(params.get('factorFrom')) || undefined);
  const [returnView,setReturnView] = useState(params.get('factorReturn') ?? '总览');
  const [dailyFrom,setDailyFrom] = useState(Number(params.get('dailyFrom')) || undefined);
  function browseFactors() {
    setEntryDraft(undefined);
    setEntrySourceLabel(undefined);
    setFactorFrom(undefined);
    setDailyFrom(undefined);
    setFactorKey('');
    setPane('factors');
  }
  function inspectVersionFactors(id:number, key = '') {
    setEntryDraft(undefined);
    setEntrySourceLabel(undefined);
    setFactorKey(key);
    setDailyFrom(undefined);
    setFactorFrom(id);
    setReturnView(initialAnalysis);
    setPane('factors');
  }
  const [entryDraft, setEntryDraft] = useState<ResearchDraft>();
  const [entrySourceLabel, setEntrySourceLabel] = useState<string>();
  const [strategies, setStrategies] = useState<QuantStrategyVersion[]>([]);
  const [experiments, setExperiments] = useState<QuantExperiment[]>([]);
  const [selectedDatasetId, setSelectedDatasetId] = useState<number | null>(Number(params.get('factorDataset')) || null);
  const [selectedExperimentId, setSelectedExperimentId] = useState<number | null>(Number(params.get('dailyExperiment')) || null);
  const [experimentDetail, setExperimentDetail] = useState<QuantExperiment>();
  const [draft, setDraft] = useState<QuantStrategyDraft>();
  const [reports,setReports] = useState<FactorDiagnosticReport[]>([]);
  const [reportError,setReportError] = useState('');
  const [readingReports,setReadingReports] = useState(false);
  const [reportRevision,reloadReports] = useState(0);
  const [prompt, setPrompt] = useState('选择盈利收益率、ROE、低负债与20日动量，构建一套偏稳健的质量价值策略；每20个交易日调仓，重视回撤与交易成本。');
  const [busy, setBusy] = useState<string>();

  async function load() {
    const [datasetValues, researchFactorValues, strategyValues, experimentValues] = await Promise.all([
      api<QuantDataset[]>('/api/quant/datasets'),
      api<ResearchFactorDefinition[]>('/api/factor-research/factors').then(values => {
        setDefinitionsError('');
        return values;
      }).catch(err => {
        setDefinitionsError(err instanceof Error ? err.message : '日频定义读取失败');
        return [];
      }),
      api<QuantStrategyVersion[]>('/api/quant/strategies'), api<QuantExperiment[]>('/api/quant/experiments')
    ]);
    const safeResearchFactors = Array.isArray(researchFactorValues) ? researchFactorValues : [];
    setDatasets(datasetValues); setResearchFactors(safeResearchFactors); setStrategies(strategyValues); setExperiments(experimentValues);

    setSelectedDatasetId(current => datasetValues.some(item=>item.id===current) ? current : datasetValues.find(item => item.status === 'READY')?.id ?? null);
    setSelectedExperimentId(current => current ?? experimentValues[0]?.id ?? null);
    setMessage('量化研究环境已同步');
  }

  useEffect(() => { load().catch(error => addToast(error instanceof Error ? error.message : '量化工作台加载失败', 'error')); }, []);
  useEffect(() => {
    if (!entryIntent) return;
    setPane('factors');
    setFactorFrom(undefined);
    setDailyFrom(undefined);
    setFactorKey('code/'+entryIntent.factorCode);
    setEntrySourceLabel(entryIntent.sourceLabel);
    if (entryIntent.draftId) {
      api<ResearchDraft>(`/api/factor-research/research-drafts/${entryIntent.draftId}`)
        .then(setEntryDraft)
        .catch(error => addToast(error instanceof Error ? error.message : '研究草稿读取失败', 'error'));
    } else {
      setEntryDraft(undefined);
    }
    onEntryIntentConsumed?.();
  }, [entryIntent?.draftId, entryIntent?.factorCode]);
  useEffect(() => {
    setDatasetQuality(undefined);
    if (!selectedDatasetId) { setDatasetQuality(undefined); return; }
    let cancelled = false;
    api<QuantDatasetQuality>(`/api/quant/datasets/${selectedDatasetId}/quality`)
      .then(value => { if (!cancelled) setDatasetQuality(Array.isArray(value?.availableFactors) ? value : { ...value, availableFactors: [] }); })
      .catch(() => { if (!cancelled) setDatasetQuality(undefined); });
    return () => { cancelled = true; };
  }, [selectedDatasetId]);
  useEffect(() => {
    if (!selectedExperimentId) { setExperimentDetail(undefined); return; }
    let cancelled = false;
    setExperimentDetail(undefined);
    const refresh = async () => {
      try {
        const value = await api<QuantExperiment>(`/api/quant/experiments/${selectedExperimentId}`);
        if (!cancelled) setExperimentDetail(value);
      } catch (error) { if (!cancelled) addToast(error instanceof Error ? error.message : '实验详情加载失败', 'error'); }
    };
    refresh(); const active = experiments.find(item => item.id === selectedExperimentId);
    const timer = active && ['QUEUED', 'RUNNING'].includes(active.status) ? window.setInterval(async () => { await refresh(); await load(); }, 1200) : undefined;
    return () => { cancelled = true; if (timer) window.clearInterval(timer); };
  }, [selectedExperimentId, experiments.find(item => item.id === selectedExperimentId)?.status]);

  async function createLearningDataset() {
    setBusy('dataset');
    try { const value = await api<QuantDataset>('/api/quant/datasets/learning-sample', { method: 'POST', body: JSON.stringify({ name: `A股多因子学习样本 ${datasets.length + 1}` }) }); await load(); setSelectedDatasetId(value.id); addToast('学习数据集已建立，质量门禁通过', 'success'); }
    catch (error) { addToast(error instanceof Error ? error.message : '学习数据创建失败', 'error'); }
    finally { setBusy(undefined); }
  }

  async function generateDraft(event: FormEvent) {
    event.preventDefault(); if (!selectedDatasetId) return;
    setBusy('agent'); setDraft(undefined);
    try { const value = await api<QuantStrategyDraft>('/api/quant/strategy-drafts', { method: 'POST', body: JSON.stringify({ datasetId: selectedDatasetId, prompt }) }); setDraft(value); addToast(value.status === 'VALIDATED' ? 'Agent 草案已通过结构与因子校验' : 'Agent 草案未通过严格校验，已保留失败记录', value.status === 'VALIDATED' ? 'success' : 'error'); }
    catch (error) { addToast(error instanceof Error ? error.message : 'Agent 草案生成失败', 'error'); }
    finally { setBusy(undefined); }
  }

  async function confirmDraft() {
    if (!draft) return; setBusy('confirm');
    try { await api<QuantStrategyVersion>(`/api/quant/strategy-drafts/${draft.id}/confirm`, { method: 'POST' }); await load(); setDraft(undefined); addToast('策略版本已锁定，可启动实验', 'success'); }
    catch (error) { addToast(error instanceof Error ? error.message : '策略确认失败', 'error'); }
    finally { setBusy(undefined); }
  }

  async function runExperiment(strategyVersionId: number) {
    setBusy(`run-${strategyVersionId}`);
    try { const value = await api<QuantExperiment>('/api/quant/experiments', { method: 'POST', body: JSON.stringify({ strategyVersionId }) }); await load(); showDailyExperiment(value.id); addToast('实验已进入受控计算队列', 'success'); }
    catch (error) { addToast(error instanceof Error ? error.message : '实验启动失败', 'error'); }
    finally { setBusy(undefined); }
  }

  async function interpret() {
    if (!selectedExperimentId) return; setBusy('interpret');
    try { const value = await api<QuantExperiment>(`/api/quant/experiments/${selectedExperimentId}/interpretations`, { method: 'POST' }); setExperimentDetail(value); addToast('Agent 已生成结构化解读', 'success'); }
    catch (error) { addToast(error instanceof Error ? error.message : '结果解读失败', 'error'); }
    finally { setBusy(undefined); }
  }
  useEffect(() => {
    let active = true;
    setReports([]);
    setReportError('');
    setReadingReports(Boolean(pane === 'factors' && selectedDatasetId));
    if (pane === 'factors' && selectedDatasetId) {
      api<FactorDiagnosticReport[]>('/api/factor-research/diagnostics?datasetId='+selectedDatasetId)
        .then(value => { if (active && Array.isArray(value)) { setReports(value); } })
        .catch(err => { if (active) { setReportError(String(err)); } })
        .finally(()=>{if (active) {setReadingReports(false);}});
    }
    return () => { active = false; };
  }, [pane, selectedDatasetId, reportRevision]);
  async function analyzeFactor(code:string) {
    if (!selectedDatasetId) {
      return false;
    }
    setBusy('factor-'+code);
    try {
      await api<FactorDiagnosticReport>('/api/factor-research/diagnostics/'+encodeURIComponent(code)+'?datasetId='+selectedDatasetId,{method:'POST'});
      reloadReports(n=>n+1);
      addToast('因子检验已保存', 'success');
      return true;
    } catch (err) {
      addToast(err instanceof Error ? err.message : '因子检验失败','error');
      return false;
    } finally {
      setBusy(undefined);
    }
  }

  const selectedDataset = datasets.find(item => item.id === selectedDatasetId);
  const selectedMetrics = experimentDetail?.result?.metrics;
  const selectedVersion = strategies.find(item => item.id === experimentDetail?.strategyVersionId);
  const selectedSpec = selectedVersion ? parseSpec(selectedVersion) : null;
  const latestPositionDate = (experimentDetail?.result?.positions ?? []).reduce((latest, item) => item.tradeDate > latest ? item.tradeDate : latest, '');
  const latestPositions = (experimentDetail?.result?.positions ?? []).filter(item => item.tradeDate === latestPositionDate);
  const draftSpec = draft?.spec;
  const availableFactors = useMemo(() => datasetQuality?.datasetId === selectedDatasetId && datasetQuality
    ? new Set(datasetQuality.availableFactors) : undefined, [datasetQuality, selectedDatasetId]);
  const inLibrary = pane === 'catalog' || pane === 'factors' || pane==='signals';
  const inLab = ['experiments', 'intraday', 'dailyResult', 'laboratory'].includes(pane);
  const primary = inLibrary ? 'catalog' : inLab ? 'experiments' : pane;
  const section = sections.find(item => item.pane === primary || item.children.some(([id]) => id === pane));
  const gridBases = paperCatalog.rows
    .filter(v => v.spec.rule.kind === 'python' && v.spec.rule.recipe && v.spec.rule.executionVersion === 2)
    .sort((a, b) => Number(listedBacktest(b)) - Number(listedBacktest(a)));
  const historyVersions = paperCatalog.rows.filter(listedBacktest);
  const gridExperiment = gridBases.find(listedBacktest);
  const fallbackVersion = initialAnalysis === '收益归因' ? historyVersions.find(v=>v.comparisonId) ?? historyVersions[0] : gridExperiment;
  const researchId = paperId ?? (!paperSeed && !comparison ? fallbackVersion?.id : undefined);
  const accounts = paperCatalog.rows.filter(v => v.started && (v.lifecycle !== 'ARCHIVED' || v.id === paperId));
  const requestedDaily = pane === 'paper' && deskRecord?.startsWith('daily-');
  const activeAccount = accounts.find(v => v.id === paperId);
  useEffect(() => {
    if (pane !== 'paper' || alphaId || paperId || requestedDaily || !accounts.length) {
      return;
    }
    const active = accounts.filter(v => lifecycleLabel(v) === '模拟中');
    const recent = [...(active.length ? active : accounts)].sort((a,b) =>
      Number(!!b.book?.fills) - Number(!!a.book?.fills) || (b.book?.last ?? '').localeCompare(a.book?.last ?? '')
      || (b.book?.fills ?? 0) - (a.book?.fills ?? 0) || (b.book ? Object.keys(b.book.positions).length : 0) - (a.book ? Object.keys(a.book.positions).length : 0));
    setPaperId(recent[0].id);
    setDeskRecord('paper-' + recent[0].id);
  }, [pane, alphaId, paperId, requestedDaily, paperCatalog.rows]);

  function openSection(next: Pane) {
    if (next === 'paper' && pane !== 'paper') {
      if (deskRecord?.startsWith('paper-')) {
        setAlphaId(undefined);
      }
      setPaperId(deskRecord?.startsWith('paper-') ? Number(deskRecord.slice('paper-'.length)) : undefined);
      setPaperDay(undefined);
    }
    setPane(next);
  }
  useEffect(()=>{
    const url = new URL(window.location.href);
    for (const key of [...Object.keys(studyViews),'account']) {
      url.searchParams.delete(key);
    }
    url.searchParams.delete('a03Pair');
    if (pane !== 'minuteExecution') {
      for (const key of ['acceptDay', 'acceptThrough', 'acceptAt', 'acceptBook', 'acceptOrders']) {
        url.searchParams.delete(key);
      }
    }
    if (pane === 'paper' && alphaId) {
      url.searchParams.set('alphaAccount', alphaId);
    } else {
      url.searchParams.delete('alphaAccount');
    }
    if (pane !== 'alphaResearch') {
      for (const id of ['alphaMechanisms','alphaStudy','proposalDay','minuteDay','minuteAt']) {
        url.searchParams.delete(id);
      }
      if (url.hash === '#minute-sources') {
        url.hash = '';
      }
    }
    if (pane !== 'longHorizon') {
      for (const key of ['horizonRule', 'horizonPeriod', 'horizonView', 'incomeView', 'incomeEra']) {
        url.searchParams.delete(key);
      }
    }
    if (pane!=='portfolioRisk') {
      url.searchParams.delete('riskAccount');
      url.searchParams.delete('riskDay');
    }
    if (pane==='instrument' && symbol) {
      url.searchParams.set('symbol',symbol);
    } else {
      url.searchParams.delete('symbol');
    }
    if (pane !== 'learning') {
      url.searchParams.delete('study');
      if (url.hash === '#quant-learning') {
        url.hash = '';
      }
    }
    if (pane !== 'studies') {
      url.searchParams.delete('quantCenter');
      url.searchParams.delete('quantStudy');
    }
    if (pane === 'studies' && !url.searchParams.has('quantStudy')) {
      url.searchParams.set('quantCenter', '1');
    }
    if (pane === 'basket') {
      url.searchParams.set('strategyBasket','1');
    } else {
      url.searchParams.delete('strategyBasket');
    }
    if (pane === 'capital') {
      url.searchParams.set('capitalLab','1');
    } else {
      url.searchParams.delete('capitalLab');
    }
    if (pane === 'statistics') {
      url.searchParams.set('financialStatistics', '1');
    } else {
      url.searchParams.delete('financialStatistics');
    }
    for (const key of ['factorDesk','factorFrom','dailyFrom','factorReturn','factorDataset']) {
      url.searchParams.delete(key);
    }
    if (pane==='factors') {
      url.searchParams.set('factorDesk',factorKey);
      if (selectedDatasetId) {
        url.searchParams.set('factorDataset',String(selectedDatasetId));
      }
      if (dailyFrom) {
        url.searchParams.set('dailyFrom',String(dailyFrom));
      }
      if (factorFrom) {
        url.searchParams.set('factorFrom',String(factorFrom));
        url.searchParams.set('factorReturn',returnView);
      }
    }
    if (pane==='intraday'  && researchId && !paperSeed && !comparison) {
      const key=Object.keys(studyViews).find(k=>studyViews[k]===initialAnalysis) ?? 'research';
      url.searchParams.set(key,String(researchId));
    } else if (pane==='paper' && paperId && !alphaId) {
      url.searchParams.set('account',String(paperId));
    }
    if (pane === 'dailyResult' && selectedExperimentId) {
      url.searchParams.set('dailyExperiment', String(selectedExperimentId));
    } else {
      url.searchParams.delete('dailyExperiment');
    }
    if (pane === 'paper' && paperDay && (paperId || alphaId)) {
      url.searchParams.set('accountDay', paperDay);
    } else {
      url.searchParams.delete('accountDay');
    }
    if (pane!=='classroom') { url.searchParams.delete('deskLesson'); }
    if (!(pane in studyTitles) && !(pane in investmentTitles) && pane!=='classroom') {
      for (const key of [...url.searchParams.keys()].filter(k=>k.startsWith('desk'))) { url.searchParams.delete(key); }
    }
    if (pane==='signals' || sections.some(item => item.pane === pane || item.children.some(([id]) => id === pane)) && pane !== 'overview') {
      url.searchParams.set('quantTab', pane);
    } else {
      url.searchParams.delete('quantTab');
    }
    if ((pane === 'catalog' || pane === 'experiments' || requestedDaily) && deskRecord) {
      url.searchParams.set('record', deskRecord);
    } else {
      url.searchParams.delete('record');
    }
    if (url.href!==window.location.href) {
      window.history.replaceState(window.history.state,'',url);
    }
  },[symbol, pane,alphaId,deskRecord,paperDay,requestedDaily,selectedExperimentId,initialAnalysis,researchId,paperId,paperSeed,comparison,factorKey,factorFrom,returnView,dailyFrom,selectedDatasetId]);
  const running = alphaCatalog.running ?? (paperCatalog.rows.filter(item => lifecycleLabel(item) === '模拟中').length + alphaCatalog.accounts.filter(a=>a.lifecycle==='RUNNING').length);
  const handoff = factorKey.startsWith('code/') ? researchFactors.find(d=>d.identity.code===factorKey.slice(5)) : undefined;
  function showDailyExperiment(id:number) {
    setDeskRecord('daily-' + id);
    setSelectedExperimentId(id);
    setPane('dailyResult');
  }
  const archive: ResearchRecord[] = [
    ...paperCatalog.rows.map(paper => ({ key: 'paper-' + paper.id, id: paper.id, name: paper.spec.rule.name,
      status: lifecycleLabel(paper), created: paper.created, paper })),
    ...experiments.map(daily => {
      const strategy = strategies.find(item => item.id === daily.strategyVersionId);
      return { key: 'daily-' + daily.id, id: daily.id, name: strategy?.name ?? '日频实验 #' + daily.id,
        status: statusText[daily.status], created: daily.createdAt, daily, spec: strategy && parseSpec(strategy) };
    }),
  ].sort((a, b) => (Date.parse(b.created ?? '') || 0) - (Date.parse(a.created ?? '') || 0));
  const backtests = archive.filter(record => !record.paper || listedBacktest(record.paper));
  function openRecord(record: ResearchRecord) {
    setDeskRecord(record.key);
    if (record.daily) {
      showDailyExperiment(record.id);
    } else {
      showPaperVersion(record.id);
    }
  }

  const librarySwitch = <nav className="quant-catalog-filters" aria-label="学习内容">
      <button className={pane === 'catalog' ? 'active' : ''} aria-pressed={pane === 'catalog'} onClick={() => setPane('catalog')}>策略</button>
      <button className={pane === 'factors' ? 'active' : ''} aria-pressed={pane === 'factors'} onClick={browseFactors}>因子</button>
      <button aria-pressed={pane==='signals'} onClick={()=>setPane('signals')}>信号与衰减</button>
    </nav>;

  return <section className="quant-workspace" data-research={inLibrary || inLab || pane === 'paper' ? primary : undefined}>
    <div className="quant-nav-dock">
      <nav className="quant-desk-nav" aria-label="量化工作台页面">
        {sections.map(item => <button key={item.pane} type="button"
          aria-current={section === item ? 'page' : undefined} onClick={() => openSection(item.pane)}>
          {item.label}{item.pane === 'paper' && running > 0 && <small aria-label={running + ' 个运行中'}>{running}</small>}
        </button>)}
      </nav>
      {section && section.children.length > 0 && <nav className="quant-desk-subnav" aria-label={section.label}>
        {section.children.map(([id, label]) => <button key={id} type="button" aria-pressed={id === pane}
          onClick={() => setPane(id)}>{label}</button>)}
      </nav>}
    </div>

    {(pane === 'paper' || pane === 'minuteExecution') &&
      <MinuteExecution key={pane} compact={pane === 'paper'} open={() => setPane('minuteExecution')} onAccount={showAccount} />}
    {pane==='personalResearch' && <PersonalResearch />}
    {pane === 'longHorizon' && <LongHorizon />}
    {pane==='alphaResearch' && <AlphaResearch onAccounts={showAlphaAccount} onPaperAccount={id => { paperCatalog.refresh(); showAccount(id); }} onExperiment={showPaperVersion}/>}
    {pane==='signals' && librarySwitch}
    {pane==='master' && <CapitalWorkspace versions={gridBases} loading={paperCatalog.loading} error={paperCatalog.error}/>}
    {(pane in studyTitles && pane!=='master') && <DeskStudy key={pane} mode={pane as DeskMode} versions={gridBases}/>}
    {pane === 'attribution' && <div className="desk-study"><div className="ds-controls"><button type="button" onClick={()=>{
      const url = new URL(window.location.href);
      url.searchParams.set('pfView','attribution');
      window.history.replaceState(null,'',url);
      setPane('portfolioPlan');
    }}>查看组合方案的行业归因 ↗</button></div></div>}
    {pane==='opportunities' && <OpportunityTerminal/>}
    {(pane in investmentTitles) && <InvestmentDesk key={pane} mode={pane as keyof typeof investmentTitles} versions={pane==='signals'||pane==='opportunities'?gridBases:paperCatalog.rows} onCompare={(v,q)=>openPaper({hypothesis:q??''},v)}/>}
    {pane==='classroom' && <StudyClassroom versions={gridBases}/>}
    {pane === 'portfolioPlan' && <PortfolioPlan versions={gridBases} loading={paperCatalog.loading} error={paperCatalog.error}/>}
    {pane === 'portfolioRisk' && <PortfolioRiskDesk accounts={accounts} preferred={paperId} loading={paperCatalog.loading} error={paperCatalog.error} open={showAccount}/>}
    {pane === 'basket' && <StrategyBasket onBack={()=>setPane('overview')} />}
    {pane === 'capital' && <CapitalStudy onBack={()=>setPane('overview')} onAccount={id=>{paperCatalog.refresh();showAccount(id);}}/>}
    {pane === 'statistics' && <div className="desk-study ds-controls"><button onClick={() => setPane('researchPanel')}>研究股票池与市场事件 ↗</button></div>}
    {pane === 'researchPanel' && <FinancialResearch query={panelQuery} apply={setPanelQuery} openDay={day => {
      setMatrixDay(day);
      setPane('dailyMatrix');
    }}/>}
    {pane === 'statistics' && <FinancialStatistics accounts={paperCatalog.rows.filter(v=>v.started)} onBack={()=>setPane('overview')} />}
    {pane === 'studies' && <AutonomousStudies onStrategies={()=>setPane('overview')}
      onSource={m=>m.tool==='EXECUTION'?showAccount(m.version,m.first):showPaperVersion(m.version)}/>}
    {pane === 'overview' && <QuantHome research={<ResearchBrief onBasket={()=>setPane('basket')} onCapital={()=>setPane('capital')} onStatistics={()=>setPane('statistics')} onStudies={id=>{
      const url = new URL(window.location.href);
      if (id) {
        url.searchParams.set('quantStudy', String(id));
      }
      window.history.replaceState(window.history.state,'',url);
      setPane('studies');
    }}/>} catalog={paperCatalog} dailyCount={experiments.length} dailyStrategies={strategies.length}
      alphaAccounts={alphaCatalog.accounts} alphaVersionsCount={alphaCatalog.versions.length}
      runningTotal={running} factorCount={researchFactors.length}
      datasetReadyCount={datasets.filter(d => d.status === 'READY').length}
      onBuild={() => openPaper({hypothesis:'',classic:'TREND'})} onFactors={browseFactors}
      onLearning={() => setPane('learning')} onAttribution={id=>showPaperVersion(id,'收益归因')}
      onAI={() => openPaper({hypothesis:''})} onAccount={showAccount} onAlphaAccount={showAlphaAccount}
      onVersion={showPaperVersion} onLab={() => setPane('experiments')}
      onMinuteExecution={() => setPane('minuteExecution')}
      onPortfolioRisk={() => setPane('portfolioRisk')}
      onMarkets={() => setPane('instrument')}/>}
    {pane === 'learning' && <LearningWorkbench versions={paperCatalog.rows} loading={paperCatalog.loading} error={paperCatalog.error}
      onAccount={showAccount} onVersion={showPaperVersion} onFactors={browseFactors} onLab={()=>setPane('experiments')}
      onCompare={(base,question)=>openPaper({hypothesis:question??''},base)}/>}
    {(pane === 'catalog' || pane === 'experiments' || pane === 'paper') && <ResearchHeader section={inLibrary ? 'catalog' : pane === 'paper' ? 'paper' : 'experiments'}
      count={paperCatalog.loading || paperCatalog.error ? undefined : inLibrary ? paperCatalog.rows.length + alphaCatalog.versions.length : pane === 'paper' ? running : backtests.length}>
      {pane === 'paper' && <button type="button" className="quant-action secondary" onClick={() => {
        const url = new URL(window.location.href);
        url.searchParams.set('pfView', 'manage');
        window.history.replaceState(window.history.state, '', url);
        setPane('portfolioPlan');
      }}>管理组合模拟账户 ↗</button>}
      {pane==='experiments' && gridExperiment && <button className="quant-action secondary" onClick={()=>showPaperVersion(gridExperiment.id,'参数实验')}>批量参数实验</button>}
      {pane === 'experiments' && <button className="quant-action research-create" onClick={() => openPaper({hypothesis: ''})}><span aria-hidden="true">＋</span>新建实验</button>}
      {inLibrary && librarySwitch}
    </ResearchHeader>}

    {(pane === 'experiments' || pane === 'catalog') && <RecordWorkbench key={pane} mode={pane}
      records={pane === 'catalog' ? [...alphaCatalog.versions.map((alpha,i)=>({id:i+1,key:'alpha-'+alpha.id,name:alpha.title,status:alpha.status,alpha})),...archive.filter(r => r.paper)] : backtests} selected={deskRecord} select={setDeskRecord}
      loading={paperCatalog.loading} error={paperCatalog.error} retry={paperCatalog.refresh}
      onOpen={openRecord} onAccount={showAccount} onFactors={inspectVersionFactors}/>}
    {pane === 'experiments' && <details className="rw-disclosure"><summary>股票池与研究路径</summary>
      <ResearchMap versions={paperCatalog.rows.filter(v => !v.backtestRemovedAt)} onExperiment={showPaperVersion} onAccount={showAccount}/></details>}

    {pane === 'experiments' && <PaperCodingJobs onOpen={showPaperVersion}/>}
    {pane === 'experiments' && <DatasetArchive/>}

    {inLab && pane !== 'experiments' && <div className="quant-catalog-toolbar">
      <button className="quant-record-link" onClick={() => setPane('experiments')}>← 实验列表</button>
      {(pane === 'laboratory' || (pane === 'intraday' && paperSeed && !comparison)) &&
        <nav className="quant-catalog-filters" aria-label="实验类型">
          <button className={pane === 'intraday' ? 'active' : ''} aria-pressed={pane === 'intraday'} onClick={() => openPaper(paperSeed ?? {hypothesis: ''})}>盘中规则</button>
          <button className={pane === 'laboratory' ? 'active' : ''} aria-pressed={pane === 'laboratory'} onClick={() => setPane('laboratory')}>日频策略</button>
        </nav>}
    </div>}
    {pane === 'dailyMatrix' && <DailyMatrix market={panelQuery.market} onMarket={market => setPanelQuery(prev => ({ ...prev, market }))} initialDay={matrixDay} onDay={setMatrixDay} openResearch={day => {
      setPanelQuery(prev => ({ ...prev, end: day, start: prev.start < day ? prev.start : initialPanelQuery(day).start, poolDay: '', snapshotDay: null }));
      setPane('researchPanel');
    }} openStock={code => {setSymbol(code); setPane('instrument');}}/>}
    {pane === 'instrument' && <StockTerminal context={marketContext} versions={paperCatalog.rows} initial={symbol} onSymbol={setSymbol} forecast={code=>{setForecastCode(code);setPane('forecast');}} experiment={showPaperVersion}/>}
    {pane === 'discovery' && <StockDiscoveryPanel addToast={addToast} setMessage={setMessage} marketContext={marketContext}
      onOpenResearch={code => { setForecastCode(code); setPane('forecast'); }} />}

    {pane === 'intraday' && !paperSeed && !comparison && <nav className="att-nav" aria-label="策略研究终端">
      <button onClick={()=>setPane('experiments')}>← 实验室</button><label>研究版本 <select aria-label="研究版本" value={researchId??''}
        onChange={e=>showPaperVersion(Number(e.target.value),initialAnalysis)}>
        {!historyVersions.some(v=>v.id===researchId) && <option value={researchId??''} disabled>选择实验</option>}
        {historyVersions.map(v=><option key={v.id} value={v.id}>#{v.id} · {v.spec.rule.name}</option>)}</select></label></nav>}
    {(pane==='paper' || pane==='catalog') && alphaCatalog.error && <div className="rw-context" role="alert">研究策略与账户读取失败 · {alphaCatalog.error}
      <button onClick={alphaCatalog.refresh}>重读研究账户</button></div>}
    {pane === 'paper' && <ExecutionWorkbench research={alphaCatalog.accounts} alphaId={alphaId} selectAlpha={showAlphaAccount} accounts={accounts} selected={alphaId ? undefined : activeAccount?.id}
      loading={paperCatalog.loading} error={paperCatalog.error} retry={paperCatalog.refresh} onSelect={showAccount}>
      {(regular, alpha, scoped) => {
        const scope = scoped ? new Map([
          ...regular.map(v => ['paper/' + v.id, v.started?.slice(0, 10)] as const),
          ...alpha.map(v => [v.id, v.first] as const),
        ]) : undefined;
        const job = !alphaId && regular.find(v => v.id === paperId)?.researchJob;
        const pair = job ? regular.filter(v => v.researchJob === job).sort((a, b) => Number(a.isControl) - Number(b.isControl)) : [];
        return <>
          <AccountRanking scope={scope} selected={alphaId ?? (paperId ? 'paper/' + paperId : '')}
            onOpen={(id, day) => {
              if (id.startsWith('paper/')) {
                showAccount(Number(id.slice(6)), day);
              } else {
                showAlphaAccount(id, day);
              }
              requestAnimationFrame(() => document.getElementById('quant-account-detail')?.scrollIntoView?.({block:'start'}));
            }}
            onChange={()=>{alphaCatalog.refresh();paperCatalog.refresh();}}/>
          <ForwardExcess regular={regular} research={alpha} preferredPair={pair}/>
        </>;
      }}
    </ExecutionWorkbench>}
    {pane === 'paper' && alphaId && alphaAccount && alphaVersion && <AlphaAccountDetail key={alphaId+(paperDay??'')} initialDay={paperDay} account={alphaAccount} version={alphaVersion}/>}
    {pane === 'paper' && alphaId && !alphaAccount && <p role="status">{alphaCatalog.versions.length ? '没有关联的研究账户。' : '正在读取研究账户…'}</p>}
    {pane === 'paper' && !alphaId && !activeAccount && !paperCatalog.loading && !paperCatalog.error && <div className="rw-context" role="status">
      <b>{requestedDaily ? '该日频实验没有关联的模拟账户。' : paperId ? '版本 #' + paperId + ' 没有关联的模拟账户。'
        : '尚无已启动的模拟账户。'}</b>
      <button onClick={() => setPane('experiments')}>查看回测实验 ↗</button></div>}
    {(pane === 'intraday' || (pane === 'paper' && !alphaId && activeAccount)) && <PaperLab
      key={`${pane}-${pane==='paper'?paperId:researchId}-${comparison?.id ?? ''}`}
      seed={pane === 'intraday' ? paperSeed : undefined} initialId={pane==='paper'?paperId:researchId} initialAnalysis={initialAnalysis} onAnalysisChange={setInitialAnalysis} onAnalysisResult={id=>showPaperVersion(id,'收益归因')} initialDay={pane === 'paper' ? paperDay : undefined} onDayChange={pane === 'paper' ? setPaperDay : undefined}
      onFactors={inspectVersionFactors} comparison={pane === 'intraday' ? comparison : undefined} accountsOnly={pane === 'paper'} catalog={paperCatalog}
      onBrowse={() => setPane('experiments')} onExperiment={showPaperVersion} onAccount={showAccount}
      onCompare={(base,question)=>openPaper({hypothesis:question??''},base)} />}

    {pane === 'overnight' && <OvernightStrategyPanel />}

    {pane === 'forecast' && <SingleStockForecastPanel addToast={addToast} setMessage={setMessage} initialCode={forecastCode} />}

    {pane === 'catalog' && <details className="rw-disclosure"><summary>从经典模板创建实验</summary>
      <ClassicLibrary onChoose={classic => openPaper({hypothesis:'',classic})}/></details>}

    {pane === 'laboratory' && <div className="quant-lab-grid">
      <aside className="quant-dataset-panel quant-panel"><div className="quant-panel-title"><span>01 / DATASET</span><h4>研究样本</h4></div>
        {datasets.length === 0 ? <div className="quant-empty"><strong>先建立一份学习样本</strong><p>30 个虚拟标的、320 个交易日，适合验证完整流程，不代表真实市场。</p></div> : <div className="quant-dataset-list">{datasets.map(item => <button type="button" className={selectedDatasetId === item.id ? 'active' : ''} onClick={() => setSelectedDatasetId(item.id)} key={item.id}><span><i data-status={item.status}/>{item.name}</span><small>{item.dataKind === 'LEARNING_SAMPLE' ? '虚拟学习数据' : '真实数据'} · {statusText[item.status] ?? item.status}</small></button>)}</div>}
        <button type="button" className="quant-action secondary" onClick={createLearningDataset} disabled={busy === 'dataset'}>{busy === 'dataset' ? '正在生成 9,600 条行情…' : '＋ 新建学习样本'}</button>
        <ResearchDatasetWizard dataset={selectedDataset} suggestedIndex={datasets.filter(item => item.dataKind === 'REAL').length + 1}
          addToast={addToast} onDatasetChanged={async value => { await load(); setSelectedDatasetId(value.id); }} />
        {selectedDataset && <dl className="quant-dataset-meta"><div><dt>区间</dt><dd>{selectedDataset.startDate ?? '—'} → {selectedDataset.endDate ?? '—'}</dd></div><div><dt>指纹</dt><dd>{selectedDataset.fingerprint?.slice(0, 12) ?? '等待生成'}</dd></div><div><dt>性质</dt><dd>{selectedDataset.dataKind === 'LEARNING_SAMPLE' ? '虚拟 / 不可用于实盘结论' : '真实数据'}</dd></div></dl>}
      </aside>
      <main className="quant-agent-panel quant-panel"><div className="quant-panel-title"><span>02 / AGENT DRAFT</span><h4>用自然语言描述假设</h4><p>Agent 只能从登记因子中组装受限策略 DSL。</p></div>
        <form onSubmit={generateDraft}><textarea aria-label="策略研究假设" rows={6} value={prompt} onChange={event => setPrompt(event.target.value)} /><div className="quant-agent-actions"><span>{selectedDataset ? `绑定数据集 #${selectedDataset.id}` : '请先选择可用数据集'}</span><button className="quant-action" disabled={!selectedDataset || busy === 'agent'}>{busy === 'agent' ? 'Agent 校验中…' : '生成策略草案'}</button></div></form>
        {draft?.status === 'FAILED' && <article className="quant-draft"><header><div><span>REJECTED DRAFT</span><h4>草案未通过研究协议</h4></div><b>不可确认</b></header><ul>{draft.validationIssues.map(issue => <li key={issue}>{issue}</li>)}</ul><p>失败响应已留痕，但不会形成策略版本或自动运行。</p></article>}
        {draftSpec && draft.status === 'VALIDATED' && <article className="quant-draft"><header><div><span>VALIDATED DRAFT</span><h4>{draftSpec.name}</h4></div><b>等待你的确认</b></header><p>{draftSpec.investmentHypothesis}</p><div className="quant-factor-weights">{draftSpec.factors.map(item => <div key={item.code}><span>{item.code}</span><i><b style={{ width: `${item.weight * 100}%` }}/></i><strong>{(item.weight * 100).toFixed(0)}%</strong></div>)}</div><footer><small>T 日收盘信号 · T+1 开盘成交 · Top {draftSpec.portfolio.topN} 等权 · 每 {draftSpec.portfolio.rebalanceEvery} 日调仓</small><button type="button" className="quant-action confirm" onClick={confirmDraft} disabled={busy === 'confirm'}>确认并锁定版本</button></footer></article>}
      </main>
      <aside className="quant-versions-panel quant-panel"><div className="quant-panel-title"><span>03 / VERSIONS</span><h4>可运行策略</h4></div>{strategies.length === 0 ? <div className="quant-empty compact"><strong>暂无已确认版本</strong><p>草案必须由你确认后才能进入实验队列。</p></div> : <div className="quant-version-list">{strategies.map(item => { const spec = parseSpec(item); return <article key={item.id}><header><span>v{item.version}</span><b>{item.name}</b></header><p>{spec?.riskBoundary ?? '已锁定策略边界'}</p><small>{item.engineVersion} · {item.strategyFingerprint.slice(0,8)}</small><button type="button" onClick={() => runExperiment(item.id)} disabled={busy === `run-${item.id}`}>{busy === `run-${item.id}` ? '正在入队…' : '启动实验'}</button></article>; })}</div>}</aside>
    </div>}

    {pane === 'factors' && <div className="quant-factor-page">
      {(entryDraft || entrySourceLabel) && <section className="quant-research-entry" aria-label="资金行为研究上下文">
        <div><span>CAPITAL HAND-OFF</span><strong>{entryDraft ? `来源于资金行为研究草稿 #${entryDraft.id}` : '来源于资金行为观察'}</strong><p>{entryDraft ? `${entryDraft.instrumentName} · ${entryDraft.observedAt} · ${entryDraft.signalCode}` : entrySourceLabel}</p></div>
        <div><b>尚未运行诊断或回测</b>{entryDraft && <small>{entryDraft.requiredNextSteps.join(' → ')}</small>}</div>
      </section>}
      {dailyFrom && <button className="quant-record-link" onClick={()=>showDailyExperiment(dailyFrom)}>← 返回日频实验 #{dailyFrom}</button>}
      <FactorWorkbench navigation={librarySwitch} definitions={researchFactors} versions={paperCatalog.rows} datasets={datasets} dataset={selectedDataset}
        available={availableFactors} chooseDataset={setSelectedDatasetId} reports={reports.filter(r=>r.analysis.datasetId===selectedDatasetId && r.analysis.datasetFingerprint===selectedDataset?.fingerprint)}
        definitionsError={definitionsError} reloadDefinitions={()=>{load().catch(()=>addToast('数据读取失败','error'));}}
        versionsError={paperCatalog.error} retryVersions={paperCatalog.refresh} readingReports={readingReports}
        reportError={reportError} retryReports={()=>reloadReports(n=>n+1)} busy={busy} onAnalyze={analyzeFactor}
        selected={handoff ? definitionKey(handoff) : factorKey} select={setFactorKey} from={factorFrom} leaveScope={browseFactors}
        onReturn={()=>{if (factorFrom) {showPaperVersion(factorFrom,returnView);}}} onVersion={id=>showPaperVersion(id, id===factorFrom ? returnView : '研究依据')}
        onUse={(asset,name)=>openPaper({factorCode:'paper:'+asset,hypothesis:'检验 '+name+' 在次日可卖时点的表现。'})}
        onCompare={(version,question)=>openPaper({hypothesis:question,signalStudy:true},version)}
        onDiscover={()=>openPaper({hypothesis:'提出一个可用五分钟价量验证的新因子，解释它可能有效的市场条件。'})}
        draft={entryDraft} toast={addToast} dailyLinks={code=>strategies.filter(v=>parseSpec(v)?.factors.some(f=>f.code===code))
          .map(v=>({name:v.name+' v'+v.version,experiments:experiments.filter(e=>e.strategyVersionId===v.id).map(e=>({id:e.id,open:()=>showDailyExperiment(e.id)}))}))}/>
    </div>}

    {pane === 'dailyResult' && <div>
      <main className="quant-results">{experimentDetail && <section className="quant-readout"><header><div><span>DATA PROVENANCE</span><h4>{experimentDetail.datasetName ?? `数据集 #${experimentDetail.datasetId ?? '—'}`}</h4></div><b>{experimentDetail.dataKind === 'LEARNING_SAMPLE' ? '虚拟学习数据 · 不可用于实盘结论' : '真实研究数据'}</b></header><p>数据指纹 {experimentDetail.datasetFingerprint.slice(0, 16)} · 引擎 {experimentDetail.engineVersion}{selectedSpec ? ` · Top ${selectedSpec.portfolio.topN} · 每 ${selectedSpec.portfolio.rebalanceEvery} 日调仓` : ''}</p></section>}<div className="quant-metrics">{[['年化收益', selectedMetrics ? percent(selectedMetrics.annualizedReturn) : '—'],['最大回撤', selectedMetrics ? percent(selectedMetrics.maxDrawdown) : '—'],['Sharpe', selectedMetrics ? selectedMetrics.sharpeRatio.toFixed(2) : '—'],['超额收益', selectedMetrics ? percent(selectedMetrics.excessReturn) : '—']].map(([label,value]) => <div key={label}><span>{label}</span><strong>{value}</strong></div>)}</div>{selectedSpec && <div className="factor-actions">{selectedSpec.factors.map(f=><button key={f.code} onClick={()=>{
          setFactorFrom(undefined);
          setDailyFrom(experimentDetail?.id);
          setSelectedDatasetId(selectedSpec.datasetId);
          setFactorKey('code/'+f.code);
          setPane('factors');
        }}>查看因子 · {researchFactors.find(d=>d.identity.code===f.code)?.name ?? f.code}</button>)}</div>}{experimentDetail?.result && <DailyAnalytics key={experimentDetail.id} experiment={experimentDetail} spec={selectedSpec}/>}
        {experimentDetail?.result && <section className="quant-readout"><header><div><span>EXECUTION EVIDENCE</span><h4>年度表现、交易与异常留痕</h4></div><b>{experimentDetail.result.trades.length} 笔成交</b></header>{experimentDetail.result.warnings.length > 0 && <ul>{experimentDetail.result.warnings.map((warning, index) => <li key={`${index}-${warning}`}>{warning}</li>)}</ul>}<div className="quant-table-wrap"><table><caption>年度表现</caption><thead><tr><th>年度</th><th>策略</th><th>等权基准</th><th>超额</th><th>最大回撤</th></tr></thead><tbody>{experimentDetail.result.annualPerformance.map(year => <tr key={year.year}><td>{year.year}</td><td>{percent(year.portfolioReturn)}</td><td>{percent(year.benchmarkReturn)}</td><td>{percent(year.excessReturn)}</td><td>{percent(year.maxDrawdown)}</td></tr>)}</tbody></table></div><div className="quant-table-wrap"><table><caption>最近成交记录</caption><thead><tr><th>信号日</th><th>成交日</th><th>标的</th><th>方向</th><th>数量</th><th>价格</th><th>费用</th></tr></thead><tbody>{experimentDetail.result.trades.slice(-20).reverse().map((trade, index) => <tr key={`${trade.tradeDate}-${trade.instrumentCode}-${index}`}><td>{trade.signalDate}</td><td>{trade.tradeDate}</td><td>{trade.instrumentCode}</td><td>{trade.side}</td><td>{trade.quantity}</td><td>{trade.price.toFixed(2)}</td><td>{trade.fee.toFixed(2)}</td></tr>)}</tbody></table></div></section>}
        {latestPositions.length > 0 && <section className="quant-readout"><header><div><span>POSITION SNAPSHOT</span><h4>期末持仓 · {latestPositionDate}</h4></div><b>{latestPositions.length} 个标的</b></header><div className="quant-table-wrap"><table><caption>回测期末可复现持仓快照</caption><thead><tr><th>标的</th><th>数量</th><th>价格</th><th>市值</th><th>权重</th></tr></thead><tbody>{latestPositions.map(position => <tr key={position.instrumentCode}><td>{position.instrumentCode}</td><td>{position.quantity}</td><td>{position.price.toFixed(2)}</td><td>{position.marketValue.toFixed(2)}</td><td>{percent(position.weight)}</td></tr>)}</tbody></table></div></section>}
        <section className="quant-readout"><header><div><span>AGENT READOUT</span><h4>只解释结果，不替你下结论</h4></div><button type="button" className="quant-action" disabled={experimentDetail?.status !== 'SUCCEEDED' || busy === 'interpret'} onClick={interpret}>{busy === 'interpret' ? '正在归纳…' : '生成结果解读'}</button></header>{experimentDetail?.status === 'FAILED' ? <p className="quant-error">{experimentDetail.errorMessage}</p> : experimentDetail?.interpretation ? <pre>{JSON.stringify(JSON.parse(experimentDetail.interpretation), null, 2)}</pre> : <p>实验完成后，可让 Agent 从表现、风险与下一轮可验证实验三个角度生成结构化解读。</p>}</section>
      </main></div>}
  </section>;
}
