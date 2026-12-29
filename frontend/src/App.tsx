import { lazy, Suspense, useEffect, useMemo, useState } from 'react';

import { AppShell } from './app/AppShell';
import { AgentView } from './features/agent/AgentView';
import { AgentRunsView } from './features/agents/AgentRunsView';
import { BriefReaderView } from './features/briefs/BriefReaderView';
import { BriefsView } from './features/briefs/BriefsView';
import { DiscoveriesView } from './features/discoveries/DiscoveriesView';
import { DashboardView } from './features/dashboard/DashboardView';
import { EvidenceView } from './features/evidence/EvidenceView';
import { FinancialsView } from './features/financials/FinancialsView';
import { InvestmentObservationView } from './features/investment-observation/InvestmentObservationView';
import { IndustryChainView } from './features/industry-chain/IndustryChainView';
import { MarketIntelView } from './features/market-intel/MarketIntelView';
import { MarketPulseView } from './features/market-pulse/MarketPulseView';
import { MajorEventView } from './features/major-events/MajorEventView';
import { NewsView } from './features/news/NewsView';
import { ResearchView } from './features/research/ResearchView';
import { SettingsView } from './features/settings/SettingsView';
import { WatchlistView } from './features/watchlist/WatchlistView';
import { GlobalMarketsView } from './features/globalMarkets/GlobalMarketsView';
import { StrategyView } from './features/strategy/StrategyView';
import { QuantResearchEntryIntent } from './features/strategy/quantTypes';
import { api } from './shared/api/client';
import type { StockDiscoveryMarketContext } from './shared/types/marketContext';
import { useViewRevision } from './shared/api/useViewRevision';
import {
  AgentRun,
  Brief,
  BriefResearchContext,
  Dashboard,
  DashboardHotspotRanking,
  EvidenceItem,
  EventCluster,
  ResearchRun,
  ResearchRunDetail,
  ResearchEvaluation,
  ResearchReport,
  ResearchThesis,
  ToastItem,
  View
} from './shared/types';

const MarketLiveView = lazy(() => import('./features/market-live/MarketLiveView'));
const AGENT_RUN_REFRESH_INTERVAL_MS = 3000;
const RESEARCH_RUN_REFRESH_INTERVAL_MS = 750;
const RESEARCH_ACTIVE_STATUSES = new Set(['RUNNING']);
const VALID_VIEWS = new Set<View>([
  'dashboard', 'briefs', 'research', 'news', 'marketLive', 'discoveries',
  'investmentObservation', 'agent', 'majorEvents', 'globalMarkets',
  'marketPulse', 'watchlist', 'marketIntel', 'industryChain', 'financials',
  'strategy', 'agents', 'settings', 'evidence'
]);
const STRATEGY_QUERY_KEYS = [
  'quantTab', 'study', 'factorDesk', 'dailyExperiment', 'dailyFrom', 'factorFrom',
  'account', 'alphaAccount', 'a03Pair', 'strategyBasket', 'capitalLab',
  'financialStatistics', 'quantStudy', 'quantCenter', 'pfView', 'record'
];

export function resolveInitialView(search = window.location.search, hash = window.location.hash): View {
  const params = new URLSearchParams(search);
  const direct = params.get('view') ?? params.get('agentView');
  if (direct && VALID_VIEWS.has(direct as View)) {
    return direct as View;
  }
  if (STRATEGY_QUERY_KEYS.some((key) => params.has(key)) || hash === '#quant-learning') {
    return 'strategy';
  }
  if (params.has('reactionEvent') || params.has('reactionSample')) {
    return 'investmentObservation';
  }
  try {
    const saved = window.localStorage.getItem('finscope.defaultView');
    if (saved && VALID_VIEWS.has(saved as View)) {
      return saved as View;
    }
  } catch {
    // Ignore storage access errors and fall back to dashboard.
  }
  return 'dashboard';
}

function readSavedTheme(): 'light' | 'dark' {
  try {
    return window.localStorage.getItem('finscope.theme') === 'light' ? 'light' : 'dark';
  } catch {
    return 'dark';
  }
}

function isResearchRunActive(status?: string) {
  return Boolean(status && RESEARCH_ACTIVE_STATUSES.has(status));
}

export default function App() {
  const [view, setView] = useState<View>(() => resolveInitialView());
  const [theme, setTheme] = useState<'light' | 'dark'>(readSavedTheme);
  const [dashboard, setDashboard] = useState<Dashboard | null>(null);
  const [marketRefreshRevision, setMarketRefreshRevision] = useState(0);
  const [pulseEntry, setPulseEntry] = useState<{ sector: string; date?: string }>();
  const [globalMarketEntry, setGlobalMarketEntry] = useState<string>();
  const [hotspotRankings, setHotspotRankings] = useState<DashboardHotspotRanking[]>([]);
  const [briefs, setBriefs] = useState<Brief[]>([]);
  const [selectedBrief, setSelectedBrief] = useState<Brief | null>(null);
  const [selectedBriefContext, setSelectedBriefContext] = useState<BriefResearchContext | null>(null);
  const [events, setEvents] = useState<EventCluster[]>([]);
  const [evidenceItems, setEvidenceItems] = useState<EvidenceItem[]>([]);
  const [researchRuns, setResearchRuns] = useState<ResearchRun[]>([]);
  const [researchTheses, setResearchTheses] = useState<ResearchThesis[]>([]);
  const [researchRunDetail, setResearchRunDetail] = useState<ResearchRunDetail | null>(null);
  const [researchReport, setResearchReport] = useState<ResearchReport | null>(null);
  const [researchBusy, setResearchBusy] = useState(false);
  const [researchReportBusy, setResearchReportBusy] = useState(false);
  const [agentRuns, setAgentRuns] = useState<AgentRun[]>([]);
  const [message, setMessage] = useState('准备就绪');
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const [watchlistTarget, setWatchlistTarget] = useState<{ code: string; reportId?: number }>();
  const [quantResearchIntent, setQuantResearchIntent] = useState<QuantResearchEntryIntent>();
  const [stockDiscoveryMarketContext, setStockDiscoveryMarketContext] = useState<StockDiscoveryMarketContext>();
  const [researchQuestionDraft, setResearchQuestionDraft] = useState('');
  const [pendingRadarEventId, setPendingRadarEventId] = useState<string | number | null>(null);
  const [dashboardRadarEventId, setDashboardRadarEventId] = useState<string | number | null>(null);
  const [newsStockSearch, setNewsStockSearch] = useState('');
  const [industryChainStockCode, setIndustryChainStockCode] = useState<string>();

  useEffect(() => {
    try {
      window.localStorage.setItem('finscope.theme', theme);
    } catch {
      // Ignore storage failures.
    }
  }, [theme]);

  useEffect(() => {
    if (view !== 'news') {
      setNewsStockSearch('');
    }
  }, [view]);

  const addToast = (toastMessage: string, type: 'success' | 'error' | 'info' = 'info') => {
    const id = Date.now();
    setToasts((current) => [...current, { id, message: toastMessage, type }]);
    setTimeout(() => {
      setToasts((current) => current.filter((toast) => toast.id !== id));
    }, 3000);
  };

  const upsertResearchRun = (run: ResearchRun) => {
    setResearchRuns((current) => [run, ...current.filter((item) => item.id !== run.id)]);
  };

  const refresh = async () => {
    // Each area publishes as soon as its request finishes; slow endpoints must not hold the workspace blank.
    const results = await Promise.allSettled([
      api<Dashboard>('/api/dashboard').then(setDashboard),
      api<DashboardHotspotRanking[]>('/api/dashboard/hotspots').then(setHotspotRankings),
      api<Brief[]>('/api/briefs').then(setBriefs),
      api<EventCluster[]>('/api/events').then(setEvents),
      api<EvidenceItem[]>('/api/evidence').then(setEvidenceItems),
      api<ResearchRun[]>('/api/research/runs').then(setResearchRuns),
      api<ResearchThesis[]>('/api/research/theses').then((theses) => {
        if (Array.isArray(theses)) {
          setResearchTheses(theses);
        }
      }),
      api<AgentRun[]>('/api/agent-runs').then(setAgentRuns)
    ]);
    const failureCount = results.filter((result) => result.status === 'rejected').length;
    if (failureCount) {
      setMessage(`部分工作区数据刷新失败（${failureCount} 项），已保留已加载内容`);
    }
  };

  useEffect(() => {
    refresh().catch((error) => setMessage(error instanceof Error ? error.message : '初始化失败'));
  }, []);

  useViewRevision(['dashboard'], () => {
    void Promise.allSettled([
      api<Dashboard>('/api/dashboard').then(setDashboard),
      api<DashboardHotspotRanking[]>('/api/dashboard/hotspots').then(setHotspotRankings)
    ]);
  });

  useEffect(() => {
    if (view !== 'agents') {
      return undefined;
    }
    let cancelled = false;
    const loadAgentRuns = async () => {
      try {
        const agentData = await api<AgentRun[]>('/api/agent-runs');
        if (!cancelled) {
          setAgentRuns(agentData);
        }
      } catch (error) {
        if (!cancelled) {
          setMessage(error instanceof Error ? error.message : 'Agent Runs 刷新失败');
        }
      }
    };
    loadAgentRuns();
    const timer = window.setInterval(loadAgentRuns, AGENT_RUN_REFRESH_INTERVAL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [view]);

  useEffect(() => {
    const runId = researchRunDetail?.run?.id;
    const status = researchRunDetail?.run?.status;
    if (!runId || !isResearchRunActive(status)) {
      return undefined;
    }
    let cancelled = false;
    const loadProgress = async () => {
      try {
        const detail = await loadResearchRunProgress(runId);
        if (!cancelled && !isResearchRunActive(detail.run.status)) {
          setMessage(`研究运行完成：${detail.run.status}`);
          addToast(`研究运行完成：${detail.run.status}`, detail.run.status === 'FAILED' ? 'error' : 'success');
          refresh().catch((error) => setMessage(error instanceof Error ? error.message : '研究结果同步失败'));
        }
      } catch (error) {
        if (!cancelled) {
          setMessage(error instanceof Error ? error.message : '研究进度同步失败');
        }
      }
    };
    const timer = window.setInterval(loadProgress, RESEARCH_RUN_REFRESH_INTERVAL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [researchRunDetail?.run?.id, researchRunDetail?.run?.status]);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    document.body.dataset.theme = theme;

    return () => {
      delete document.documentElement.dataset.theme;
      delete document.body.dataset.theme;
    };
  }, [theme]);

  const currentTitle = useMemo(() => {
    if (view === 'briefReader') {
      return 'Brief Reader';
    }
    switch (view) {
      case 'dashboard':
        return 'Dashboard';
      case 'agent':
        return 'Agent · 全域问答';
      case 'briefs':
        return 'Briefs';
      case 'research':
        return 'Research';
      case 'news':
        return 'News Wire · 市场资讯';
      case 'marketLive':
        return '盘中脉搏';
      case 'discoveries':
        return '市场发现';
      case 'investmentObservation':
        return 'Investment Observation · 投资观察';
      case 'evidence':
        return 'Evidence Ledger';
      case 'agents':
        return 'Agent Runs';
      case 'settings':
        return 'Settings';
      case 'watchlist':
        return 'Watchlist';
      case 'marketIntel':
        return 'Market Intel · 资金行为';
      case 'globalMarkets':
        return '全球行情';
      case 'marketPulse':
        return 'Market Pulse · 市场机会';
      case 'industryChain':
        return 'Industry Graph · 产业链图谱';
      case 'financials':
        return 'Financials · 公司财报';
      case 'strategy':
        return 'Strategy Workbench';
      case 'majorEvents':
        return 'Major Event Timeline · 大事记';
      default:
        return 'Dashboard';
    }
  }, [view]);

  async function openBrief(date: string) {
    setMessage('正在打开简报');
    try {
      const [detail, context] = await Promise.all([
        api<Brief>(`/api/briefs/${date}`),
        api<BriefResearchContext>(`/api/briefs/${date}/research-context`)
      ]);
      setSelectedBrief(detail);
      setSelectedBriefContext(context);
      setView('briefReader');
      setMessage('简报已打开');
    } catch (error) {
      setMessage(error instanceof Error ? error.message : '简报打开失败');
    }
  }

  async function loadResearchRunProgress(id: number) {
    const [detail, runs] = await Promise.all([
      api<ResearchRunDetail>(`/api/research/runs/${id}`),
      api<ResearchRun[]>('/api/research/runs')
    ]);
    setResearchRunDetail(detail);
    setResearchRuns(runs);
    return detail;
  }

  async function openResearchRun(id: number) {
    setResearchReport(null);
    const detail = await loadResearchRunProgress(id);
    if (isResearchRunActive(detail.run.status)) {
      setMessage('研究运行已启动，正在同步进度');
    }
    return detail;
  }

  async function openResearchReport(id: number) {
    setResearchReportBusy(true);
    setMessage('正在打开研究报告');
    try {
      const report = await api<ResearchReport>(`/api/research/runs/${id}/report`);
      setResearchReport(report);
      setMessage('研究报告已打开');
    } catch (error) {
      const message = error instanceof Error ? error.message : '研究报告打开失败';
      setMessage(message);
      addToast(message, 'error');
    } finally {
      setResearchReportBusy(false);
    }
  }

  async function regenerateResearchReport(id: number) {
    setResearchReportBusy(true);
    setMessage('正在补建研究报告');
    try {
      const report = await api<ResearchReport>(`/api/research/runs/${id}/report/regenerate`, { method: 'POST' });
      setResearchReport(report);
      await loadResearchRunProgress(id);
      setMessage('研究报告已补建并打开');
      addToast('研究报告已补建完成', 'success');
    } catch (error) {
      const message = error instanceof Error ? error.message : '研究报告补建失败';
      setMessage(message);
      addToast(message, 'error');
    } finally {
      setResearchReportBusy(false);
    }
  }

  async function resumeResearchRun(id: number) {
    setResearchBusy(true);
    setMessage('正在从检查点恢复研究');
    try {
      await api<ResearchRun>(`/api/research/runs/${id}/resume`, { method: 'POST' });
      await loadResearchRunProgress(id);
      setMessage('研究已从检查点恢复');
      addToast('研究已从检查点恢复，正在继续执行', 'success');
    } catch (error) {
      const nextMessage = error instanceof Error ? error.message : '研究恢复失败';
      setMessage(nextMessage);
      addToast(nextMessage, 'error');
    } finally {
      setResearchBusy(false);
    }
  }

  async function evaluateResearchRun(id: number) {
    setMessage('正在运行离线评测');
    try {
      const evaluation = await api<ResearchEvaluation>(`/api/research/runs/${id}/evaluations`, { method: 'POST' });
      await loadResearchRunProgress(id);
      setMessage(`离线评测完成：${evaluation.score} 分`);
      addToast(`离线评测 ${evaluation.score} 分 · ${evaluation.gateStatus}`, evaluation.gateStatus === 'PASS' ? 'success' : 'error');
    } catch (error) {
      const nextMessage = error instanceof Error ? error.message : '离线评测失败';
      setMessage(nextMessage);
      addToast(nextMessage, 'error');
    }
  }

  async function deleteResearchRun(id: number) {
    await api<void>(`/api/research/runs/${id}`, { method: 'DELETE' });
    setResearchRuns((current) => current.filter((run) => run.id !== id));
    if (researchRunDetail?.run.id === id) {
      setResearchRunDetail(null);
    }
    if (researchReport?.researchRunId === id) {
      setResearchReport(null);
    }
    setMessage('研究运行已删除');
    addToast('研究运行已删除', 'success');
  }

  async function runResearch(input: {
    thesisId?: number;
    mode: 'QUICK' | 'DEEP';
    runDate: string;
    themeCodes: string[];
  }) {
    setResearchBusy(true);
    setMessage('正在启动研究运行');
    try {
      const run = await api<ResearchRun>('/api/research/runs', {
        method: 'POST',
        body: JSON.stringify(input)
      });
      if (pendingRadarEventId !== null) {
        try {
          await api(`/api/research-radar/events/${pendingRadarEventId}/research-links/${run.id}`, {
            method: 'POST', body: JSON.stringify({ question: researchQuestionDraft })
          });
        } catch (linkError) {
          addToast(linkError instanceof Error ? linkError.message : '雷达事件与研究运行关联失败', 'error');
        } finally {
          setPendingRadarEventId(null);
        }
      }
      upsertResearchRun(run);
      const detail = await openResearchRun(run.id);
      if (isResearchRunActive(detail.run.status)) {
        setMessage('研究运行已启动，正在同步进度');
        addToast('研究运行已启动，正在同步进度', 'info');
      } else {
        setMessage(`研究运行完成：${detail.run.status}`);
        addToast(`研究运行完成：${detail.run.status}`, detail.run.status === 'FAILED' ? 'error' : 'success');
      }
    } catch (error) {
      const message = error instanceof Error ? error.message : '研究运行失败';
      setMessage(message);
      addToast(message, 'error');
    } finally {
      setResearchBusy(false);
    }
  }

  async function createResearchThesis(input: Omit<ResearchThesis, 'id' | 'status' | 'createdAt' | 'updatedAt'>) {
    const thesis = await api<ResearchThesis>('/api/research/theses', {
      method: 'POST',
      body: JSON.stringify(input)
    });
    setResearchTheses((current) => [thesis, ...current.filter((item) => item.id !== thesis.id)]);
    addToast('研究命题已创建', 'success');
    return thesis;
  }

  async function refreshWorkspace() {
    setMessage('正在刷新');
    if (view === 'marketLive') {
      setMarketRefreshRevision(current => current + 1);
      setMessage('已请求最新分钟快照');
      return;
    }
    if (view === 'discoveries' || view === 'dashboard' || view === 'globalMarkets') {
      setMarketRefreshRevision((current) => current + 1);
    }
    try {
      await refresh();
      setMessage('数据已同步');
    } catch (error) {
      setMessage(error instanceof Error ? error.message : '刷新失败');
    }
  }

  return (
    <AppShell
      view={view}
      currentTitle={currentTitle}
      theme={theme}
      message={message}
      toasts={toasts}
      onChangeView={(nextView) => {
        setPulseEntry(undefined);
        if (nextView !== 'globalMarkets' || view !== 'globalMarkets') {
          setGlobalMarketEntry(undefined);
        }
        setView(nextView);
      }}
      onToggleTheme={() => setTheme((current) => current === 'dark' ? 'light' : 'dark')}
      onRefresh={refreshWorkspace}
    >
      {view === 'agent' && <AgentView />}
      {view === 'dashboard' && (
        <DashboardView
          dashboard={dashboard}
          hotspotRankings={hotspotRankings}
          marketRefreshRevision={marketRefreshRevision}
          researchRuns={researchRuns}
          agentRuns={agentRuns}
          onChangeView={(nextView, marketId, date) => {
            setPulseEntry(nextView === 'marketPulse' && marketId ? { sector: marketId, date } : undefined);
            setGlobalMarketEntry(nextView === 'globalMarkets' ? marketId : undefined);
            setView(nextView);
          }}
          onOpenRadarEvent={(eventId) => {
            setDashboardRadarEventId(eventId);
            setView('news');
          }}
        />
      )}
      {view === 'briefs' && (
        <BriefsView
          briefs={briefs}
          onChanged={refresh}
          setMessage={setMessage}
          onOpenBrief={openBrief}
        />
      )}
      {view === 'briefReader' && (
        <BriefReaderView
          brief={selectedBrief}
          researchContext={selectedBriefContext}
          onBack={() => setView('briefs')}
        />
      )}
      {view === 'research' && (
        <ResearchView
          initialQuestion={researchQuestionDraft}
          runs={researchRuns}
          theses={researchTheses}
          detail={researchRunDetail}
          report={researchReport}
          busy={researchBusy}
          reportBusy={researchReportBusy}
          onRun={runResearch}
          onCreateThesis={createResearchThesis}
          onOpenRun={openResearchRun}
          onOpenReport={openResearchReport}
          onRegenerateReport={regenerateResearchReport}
          onResumeRun={resumeResearchRun}
          onEvaluateRun={evaluateResearchRun}
          onDeleteRun={deleteResearchRun}
          onCloseReport={() => setResearchReport(null)}
        />
      )}
      {view === 'news' && (
        <NewsView
          setMessage={setMessage}
          addToast={addToast}
          initialRadarEventId={dashboardRadarEventId}
          initialLiveQuery={newsStockSearch}
          onInitialRadarEventOpened={() => setDashboardRadarEventId(null)}
          onResearch={(eventId, question) => {
            setPendingRadarEventId(eventId);
            setResearchQuestionDraft(question);
            setResearchReport(null);
            setView('research');
            setMessage('研究问题已预填，请补充研究对象后再创建命题');
          }}
          onOpenMajorEvents={() => setView('majorEvents')}
        />
      )}
      {view === 'marketLive' && <Suspense fallback={<p>正在打开盘中脉搏…</p>}>
        <MarketLiveView refreshRevision={marketRefreshRevision} />
      </Suspense>}
      {view === 'discoveries' && <DiscoveriesView refreshRevision={marketRefreshRevision} />}
      {view === 'investmentObservation' && (
        <InvestmentObservationView
          setMessage={setMessage}
          addToast={addToast}
          onOpenMajorEvents={() => setView('majorEvents')}
          onOpenNews={(query) => {
            setDashboardRadarEventId(null);
            setNewsStockSearch(query);
            setView('news');
          }}
          onResearch={(question) => {
            setResearchQuestionDraft(question);
            setView('research');
            setMessage('已带入事件与行情对照，请确认研究问题');
          }}
        />
      )}
      {view === 'evidence' && <EvidenceView evidenceItems={evidenceItems} events={events} onOpenNews={() => setView('news')} />}
      {view === 'agents' && <AgentRunsView agentRuns={agentRuns} />}
      {view === 'settings' && (
        <SettingsView
          setMessage={setMessage}
          theme={theme}
          onToggleTheme={() => setTheme((current) => (current === 'dark' ? 'light' : 'dark'))}
          onNavigate={setView}
        />
      )}
      {view === 'watchlist' && <WatchlistView addToast={addToast} setMessage={setMessage}
        initialTarget={watchlistTarget} onTargetConsumed={() => setWatchlistTarget(undefined)}
        onOpenIndustryChain={(stockCode) => { setIndustryChainStockCode(stockCode); setView('industryChain'); }} />}
      {view === 'globalMarkets' && <GlobalMarketsView initialMarket={globalMarketEntry} refreshRevision={marketRefreshRevision} />}
      {view === 'marketPulse' && <MarketPulseView entry={pulseEntry} addToast={addToast} setMessage={setMessage}
        onOpenWatchlist={(code, reportId) => { setWatchlistTarget(code ? { code, reportId } : undefined); setView('watchlist'); }}
        onOpenEvent={(change) => {
          const url = new URL(window.location.href);
          ['reactionEvent', 'reactionSample', 'reactionStock'].forEach(key => url.searchParams.delete(key));
          if (change.sampleId) {
            url.searchParams.set('reactionSample', String(change.sampleId));
          } else if (change.eventKey) {
            url.searchParams.set('reactionEvent', change.eventKey);
          }
          window.history.replaceState({}, '', url);
          setView('investmentObservation');
        }}
        onOpenStock={(stockCode) => { setIndustryChainStockCode(stockCode); setView('industryChain'); }}
        onOpenStockDiscovery={(context) => { setStockDiscoveryMarketContext(context); setView('strategy'); }} />}
      {view === 'industryChain' && <IndustryChainView addToast={addToast} setMessage={setMessage}
        initialStockCode={industryChainStockCode}
        onOpenNewsEvent={(eventId) => { setDashboardRadarEventId(eventId); setView('news'); }} />}
      {view === 'marketIntel' && <MarketIntelView addToast={addToast} setMessage={setMessage} onOpenQuantResearch={(intent) => { setQuantResearchIntent(intent); setView('strategy'); }} />}
      {view === 'financials' && <FinancialsView addToast={addToast} setMessage={setMessage} />}
      {view === 'strategy' && <StrategyView addToast={addToast} setMessage={setMessage} entryIntent={quantResearchIntent}
        marketContext={stockDiscoveryMarketContext} onEntryIntentConsumed={() => setQuantResearchIntent(undefined)} />}
      {view === 'majorEvents' && <MajorEventView addToast={addToast} />}
    </AppShell>
  );
}
