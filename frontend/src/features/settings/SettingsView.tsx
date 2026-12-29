import { useCallback, useEffect, useState } from 'react';

import { api } from '../../shared/api/client';
import type { View } from '../../shared/types';
import { parseAgentEndpoint } from '../agent/agentClient';
import './SettingsView.css';

type ServiceStatus = {
  state: 'checking' | 'online' | 'offline' | 'unconfigured';
  detail: string;
  latencyMs?: number;
};

type ExportRecord = {
  path: string;
  exportedAt: string;
};

const DEFAULT_VIEW_KEY = 'finscope.defaultView';
const EXPORT_HISTORY_KEY = 'finscope.settings.exportHistory';

const DEFAULT_VIEW_OPTIONS: Array<{ value: View; label: string }> = [
  { value: 'dashboard', label: 'Dashboard · 今日总览' },
  { value: 'news', label: 'News Wire · 实时资讯' },
  { value: 'marketLive', label: '盘中脉搏 · 分钟异动' },
  { value: 'discoveries', label: '市场发现 · 产业与联动' },
  { value: 'globalMarkets', label: '全球行情 · 指数与资产' },
  { value: 'marketPulse', label: 'Market Pulse · 市场状态' },
  { value: 'watchlist', label: 'Watchlist · 自选观察' },
  { value: 'strategy', label: 'Strategy · 策略工作台' },
  { value: 'agent', label: 'Agent · 全域问答' },
  { value: 'majorEvents', label: 'Timeline · 大事记' }
];

function readExportHistory(): ExportRecord[] {
  try {
    const raw = window.localStorage.getItem(EXPORT_HISTORY_KEY);
    const parsed: unknown = raw ? JSON.parse(raw) : [];
    if (!Array.isArray(parsed)) {
      return [];
    }
    return parsed
      .filter((item): item is ExportRecord => Boolean(item && typeof item.path === 'string' && typeof item.exportedAt === 'string'))
      .slice(0, 5);
  } catch {
    return [];
  }
}

function inspectLocalStorage() {
  try {
    let keys = 0;
    let bytes = 0;
    let globalWatchlistCount = 0;
    let agentTitlesCount = 0;

    for (let i = 0; i < window.localStorage.length; i++) {
      const k = window.localStorage.key(i);
      if (!k) {
        continue;
      }
      const v = window.localStorage.getItem(k) ?? '';
      keys += 1;
      bytes += (k.length + v.length) * 2;
      if (k === 'finscope.global-markets.watchlist.v1') {
        try {
          const parsed = JSON.parse(v);
          if (Array.isArray(parsed)) {
            globalWatchlistCount = parsed.length;
          }
        } catch {
          // ignore malformed local value
        }
      }
      if (k.startsWith('weavria.finscope.sessionTitles:')) {
        try {
          const parsed = JSON.parse(v);
          if (parsed && typeof parsed === 'object') {
            agentTitlesCount += Object.keys(parsed).length;
          }
        } catch {
          // ignore malformed local value
        }
      }
    }
    return { keys, bytes, globalWatchlistCount, agentTitlesCount };
  } catch {
    return { keys: 0, bytes: 0, globalWatchlistCount: 0, agentTitlesCount: 0 };
  }
}

export function SettingsView({
  setMessage,
  theme = 'dark',
  onToggleTheme,
  onNavigate
}: {
  setMessage: (message: string) => void;
  theme?: 'light' | 'dark';
  onToggleTheme?: () => void;
  onNavigate?: (view: View) => void;
}) {
  const [backendStatus, setBackendStatus] = useState<ServiceStatus>({ state: 'checking', detail: '检测后端接口…' });
  const [sidecarStatus, setSidecarStatus] = useState<ServiceStatus>({ state: 'checking', detail: '检测 Agent Sidecar…' });
  const [exporting, setExporting] = useState(false);
  const [exportHistory, setExportHistory] = useState<ExportRecord[]>(readExportHistory);
  const [defaultView, setDefaultView] = useState<View>(() => {
    try {
      const saved = window.localStorage.getItem(DEFAULT_VIEW_KEY) as View | null;
      return saved && DEFAULT_VIEW_OPTIONS.some((o) => o.value === saved) ? saved : 'dashboard';
    } catch {
      return 'dashboard';
    }
  });
  const [storageStats, setStorageStats] = useState(inspectLocalStorage);

  const probeServices = useCallback(async () => {
    setBackendStatus({ state: 'checking', detail: '正在请求 /api/dashboard…' });
    const startBackend = performance.now();
    try {
      await api('/api/dashboard');
      setBackendStatus({
        state: 'online',
        detail: 'Spring Boot 后端连接正常',
        latencyMs: Math.max(1, Math.round(performance.now() - startBackend))
      });
    } catch (error) {
      setBackendStatus({
        state: 'offline',
        detail: error instanceof Error ? error.message : '无法连接后端服务'
      });
    }

    const endpoint = parseAgentEndpoint(import.meta.env.VITE_WEAVRIA_AGENT_URL);
    if (!endpoint) {
      setSidecarStatus({ state: 'unconfigured', detail: '未配置 VITE_WEAVRIA_AGENT_URL' });
      return;
    }
    setSidecarStatus({ state: 'checking', detail: `正在连接 ${endpoint.href}…` });
    const startSidecar = performance.now();
    try {
      const res = await fetch(`${endpoint.href}/api/sessions`);
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      const sessions = await res.json();
      const count = Array.isArray(sessions) ? sessions.length : 0;
      setSidecarStatus({
        state: 'online',
        detail: `${endpoint.href} · ${count} 个会话`,
        latencyMs: Math.max(1, Math.round(performance.now() - startSidecar))
      });
    } catch (error) {
      setSidecarStatus({
        state: 'offline',
        detail: `${endpoint.href} 暂不可达${error instanceof Error ? `（${error.message}）` : ''}`
      });
    }
  }, []);

  useEffect(() => {
    void probeServices();
  }, [probeServices]);

  async function exportData() {
    setExporting(true);
    try {
      const result = await api<{ path: string }>('/api/exports', { method: 'POST' });
      const record: ExportRecord = {
        path: result.path,
        exportedAt: new Date().toLocaleString('zh-CN', { hour12: false })
      };
      const next = [record, ...exportHistory.filter((item) => item.path !== record.path)].slice(0, 5);
      setExportHistory(next);
      try {
        window.localStorage.setItem(EXPORT_HISTORY_KEY, JSON.stringify(next));
      } catch {
        // ignore storage errors
      }
      setStorageStats(inspectLocalStorage());
      setMessage(`导出完成：${result.path}`);
    } catch (error) {
      setMessage(error instanceof Error ? `导出失败：${error.message}` : '导出失败');
    } finally {
      setExporting(false);
    }
  }

  function handleDefaultViewChange(nextView: View) {
    setDefaultView(nextView);
    try {
      if (nextView === 'dashboard') {
        window.localStorage.removeItem(DEFAULT_VIEW_KEY);
      } else {
        window.localStorage.setItem(DEFAULT_VIEW_KEY, nextView);
      }
    } catch {
      // ignore storage errors
    }
    setStorageStats(inspectLocalStorage());
    const label = DEFAULT_VIEW_OPTIONS.find((item) => item.value === nextView)?.label ?? nextView;
    setMessage(`默认启动首页已设为：${label}`);
  }

  function clearAgentTitleOverrides() {
    try {
      const toRemove: string[] = [];
      for (let i = 0; i < window.localStorage.length; i++) {
        const key = window.localStorage.key(i);
        if (key?.startsWith('weavria.finscope.sessionTitles:')) {
          toRemove.push(key);
        }
      }
      toRemove.forEach((key) => window.localStorage.removeItem(key));
      setStorageStats(inspectLocalStorage());
      setMessage('已清除本地 Agent 自定义会话名称');
    } catch {
      setMessage('无法访问浏览器本地存储');
    }
  }

  function resetUiPreferences() {
    try {
      window.localStorage.removeItem(DEFAULT_VIEW_KEY);
      window.localStorage.removeItem('finscope.sidebar.collapsed');
      setDefaultView('dashboard');
      setStorageStats(inspectLocalStorage());
      setMessage('已重置默认首页与侧栏偏好');
    } catch {
      setMessage('无法访问浏览器本地存储');
    }
  }

  const statusText: Record<ServiceStatus['state'], string> = {
    checking: '检测中',
    online: '在线',
    offline: '离线',
    unconfigured: '未配置'
  };

  return (
    <section className="settings-center" aria-label="本地设置">
      <header className="settings-hero">
        <div>
          <span className="settings-kicker">
            <i aria-hidden="true" />
            LOCAL WORKBENCH CONTROL
          </span>
          <h3>工作台控制中心</h3>
          <p>管理本地优先存储（SQLite + Markdown Vault）、实时诊断服务连通性，并配置个性化研究偏好。</p>
        </div>
        <button type="button" className="settings-action" onClick={() => void probeServices()}>
          ↻ 重新检测服务
        </button>
      </header>

      <div className="settings-health-grid" aria-label="服务健康状态">
        <article className={`settings-health-card is-${backendStatus.state}`}>
          <div className="settings-health-top">
            <span>FinScope 后端 API</span>
            <b className="settings-status-pill">
              <i aria-hidden="true" />
              {statusText[backendStatus.state]}
            </b>
          </div>
          <strong>{backendStatus.latencyMs != null ? `${backendStatus.latencyMs} ms` : '—'}</strong>
          <small>{backendStatus.detail}</small>
        </article>

        <article className={`settings-health-card is-${sidecarStatus.state}`}>
          <div className="settings-health-top">
            <span>Weavria Agent Sidecar</span>
            <b className="settings-status-pill">
              <i aria-hidden="true" />
              {statusText[sidecarStatus.state]}
            </b>
          </div>
          <strong>{sidecarStatus.latencyMs != null ? `${sidecarStatus.latencyMs} ms` : '—'}</strong>
          <small>{sidecarStatus.detail}</small>
        </article>

        <article className="settings-health-card is-neutral">
          <div className="settings-health-top">
            <span>浏览器本地配置</span>
            <b className="settings-status-pill">{storageStats.keys} 项</b>
          </div>
          <strong>{(storageStats.bytes / 1024).toFixed(1)} KB</strong>
          <small>
            全球行情自选 {storageStats.globalWatchlistCount} 只 · Agent 自定义会话名 {storageStats.agentTitlesCount} 条
          </small>
        </article>
      </div>

      <div className="settings-deck">
        <section className="settings-panel">
          <header>
            <h4>导出与恢复</h4>
            <span>SQLite + Vault + Manifest</span>
          </header>
          <div className="settings-panel-body">
            <p className="settings-muted">
              本地优先存储，导出包包含 <code>data/finance.db</code>、Markdown Vault 与清单文件，可用于跨设备迁移或离线归档。
            </p>
            <div className="settings-btn-row">
              <button type="button" className="primary-button" disabled={exporting} onClick={() => void exportData()}>
                {exporting ? '正在打包…' : '生成备份包'}
              </button>
            </div>
            {exportHistory.length > 0 && (
              <div className="settings-export-history" aria-label="最近导出记录">
                <h5>最近备份记录</h5>
                <ul>
                  {exportHistory.map((item) => (
                    <li key={item.path}>
                      <code>{item.path}</code>
                      <time>{item.exportedAt}</time>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </section>

        <section className="settings-panel">
          <header>
            <h4>工作台偏好</h4>
            <span>即时生效 · 仅存本地浏览器</span>
          </header>
          <div className="settings-panel-body">
            <div className="settings-pref-row">
              <div>
                <strong>界面主题</strong>
                <small>当前为{theme === 'dark' ? '深色星空玻璃' : '浅色高对比'}模式，已自动记住偏好。</small>
              </div>
              {onToggleTheme && (
                <button type="button" className="settings-action" onClick={onToggleTheme}>
                  切换至{theme === 'dark' ? '浅色' : '深色'}
                </button>
              )}
            </div>

            <div className="settings-pref-row">
              <div>
                <label htmlFor="settings-default-view"><strong>默认启动首页</strong></label>
                <small>直接访问根地址时自动打开的目标工作台（不覆盖深链参数）。</small>
              </div>
              <select
                id="settings-default-view"
                aria-label="默认启动首页"
                value={defaultView}
                onChange={(event) => handleDefaultViewChange(event.target.value as View)}
              >
                {DEFAULT_VIEW_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>{option.label}</option>
                ))}
              </select>
            </div>

            <div className="settings-pref-row">
              <div>
                <strong>本地缓存清理</strong>
                <small>仅清理浏览器偏好或会话重命名缓存，不会影响 SQLite 数据库与 Vault 笔记。</small>
              </div>
              <div className="settings-btn-row">
                <button type="button" className="settings-action" onClick={clearAgentTitleOverrides}>
                  清空会话重命名
                </button>
                <button type="button" className="settings-action" onClick={resetUiPreferences}>
                  重置界面偏好
                </button>
              </div>
            </div>

            {onNavigate && (
              <div className="settings-quick-links">
                <span>快捷入口</span>
                <button type="button" onClick={() => onNavigate('agents')}>查看 Agent 运行追踪 ↗</button>
                <button type="button" onClick={() => onNavigate('globalMarkets')}>打开全球行情 ↗</button>
              </div>
            )}
          </div>
        </section>
      </div>
    </section>
  );
}
