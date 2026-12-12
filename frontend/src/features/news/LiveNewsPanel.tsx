import { useEffect, useRef, useState } from 'react';
import { api } from '../../shared/api/client';
import { useViewRevision } from '../../shared/api/useViewRevision';
import { dateTime } from '../investment-observation/reactionTypes';
import { NewsReportDrawer } from './NewsReportDrawer';
import { initialQuery, queryParams } from './newsWindowTypes';
import type { NewsPage, NewsQuery, NewsReport, NewsSelection, SavedFilter } from './newsWindowTypes';
import './newsWindow.css';
import { NewsFeed, NewsHighlights, NewsSourceHealth } from './NewsWireFeed';
import './newsWire.css';

export function LiveNewsPanel({
  setMessage,
  addToast,
  onOpenMajorEvents,
  initialSearch = '',
}: {
  setMessage: (message: string) => void;
  addToast: (message: string, type?: 'success' | 'error' | 'info') => void;
  onOpenMajorEvents?: () => void;
  initialSearch?: string;
}) {
  const [query, setQuery] = useState<NewsQuery>(() => ({
    ...initialQuery, query: initialSearch, channel: initialSearch ? 'ALL' : 'WIRE',
  }));
  const [draft, setDraft] = useState(query);
  const [page, setPage] = useState<NewsPage>();
  const [pending, setPending] = useState(false);
  const [filters, setFilters] = useState<SavedFilter[]>([]);
  const [filterName, setFilterName] = useState('');
  const [categories, setCategories] = useState<Array<{ code: string; name: string }>>([]);
  const [selected, setSelected] = useState<NewsSelection>();
  const [savedItems, setSavedItems] = useState<Set<string>>(new Set());
  const [compact, setCompact] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [syncing, setSyncing] = useState(false);
  const workspace = useRef<HTMLElement>(null);
  const request = useRef(0);
  const firstPage = useRef<NewsPage>();
  const activeLoad = useRef(false);
  const recheck = useRef(false);
  const queryRef = useRef(query);
  queryRef.current = query;

  async function load(target: NewsQuery, background = false) {
    if (background && activeLoad.current) {
      recheck.current = true;
      return;
    }
    const sequence = ++request.current;
    if (!background) {
      activeLoad.current = true;
      setLoading(true);
    }
    try {
      const next = await api<NewsPage>(`/api/news/window?${queryParams(target)}`);
      if (!next || !Array.isArray(next.items)) {
        throw new Error('资讯接口未返回有效列表，请确认后端已更新后重试');
      }
      if (sequence !== request.current) {
        return;
      }
      if (background && firstPage.current) {
        setPage(current => current && { ...current, sourceHealth: next.sourceHealth });
        setPending(hasNewReports(firstPage.current, next));
      } else {
        if (target.page === 0) {
          firstPage.current = next;
          setPending(false);
        }
        setPage(next);
      }
      setError('');
      setMessage('已读取本地新闻窗口');
    } catch (cause) {
      if (sequence === request.current) {
        setError(cause instanceof Error ? cause.message : '新闻读取失败，请重试');
      }
    } finally {
      if (sequence === request.current && !background) {
        activeLoad.current = false;
        setLoading(false);
        if (recheck.current) {
          recheck.current = false;
          refreshHead();
        }
      }
    }
  }

  function refreshHead() {
    void load({ ...queryRef.current, page: 0, asOfSequence: 0, asOfTime: undefined }, true);
  }

  useEffect(() => {
    void load(query);
    return () => {
      request.current++;
    };
  }, [query]);

  useEffect(() => {
    const dismiss = (event: Event) => {
      workspace.current?.querySelectorAll<HTMLDetailsElement>('details[open]:has(> .wire-pop)').forEach(panel => {
        if (event instanceof KeyboardEvent && event.key === 'Escape') {
          panel.open = false;
          panel.querySelector('summary')?.focus();
        } else if (!(event instanceof KeyboardEvent) && !panel.contains(event.target as Node)) {
          panel.open = false;
        }
      });
    };
    document.addEventListener('pointerdown', dismiss);
    document.addEventListener('keydown', dismiss);
    return () => {
      document.removeEventListener('pointerdown', dismiss);
      document.removeEventListener('keydown', dismiss);
    };
  }, []);

  useEffect(() => {
    let active = true;
    void Promise.all([
      api<SavedFilter[]>('/api/news/window/filters'),
      api<Array<{ code: string; name: string }>>('/api/news/categories'),
    ])
      .then(([saved, enabled]) => {
        if (active) {
          setFilters(Array.isArray(saved) ? saved : []);
          setCategories(Array.isArray(enabled) ? enabled : []);
        }
      })
      .catch(() => {
        if (active) {
          addToast('保存的筛选或分类暂时无法读取，可继续浏览资讯', 'info');
        }
      });
    return () => {
      active = false;
    };
  }, []);

  useViewRevision(['news'], () => {
    void api<SavedFilter[]>('/api/news/window/filters')
      .then((values) => {
        if (Array.isArray(values)) {
          setFilters(values);
        }
      })
      .catch(() => {
        /* Keep the last known counts if the backend is temporarily unavailable. */
      });
    refreshHead();
  });

  function apply(next: NewsQuery) {
    setDraft(next);
    firstPage.current = undefined;
    setPage(undefined);
    setPending(false);
    setQuery({ ...next, page: 0, asOfSequence: 0, asOfTime: undefined });
  }

  function markRead(id: string, version: number) {
    const mark = (item: NewsReport) => item.id === id ? {
      ...item,
      readVersion: Math.max(item.readVersion, version),
      unread: Math.max(item.readVersion, version) < item.contentVersion,
    } : item;
    const update = (current?: NewsPage) => current ? {
      ...current, items: current.items.map(mark), highlights: current.highlights?.map(mark),
    } : current;
    setPage(update);
    firstPage.current = update(firstPage.current);
  }

  async function saveFilter() {
    try {
      const saved = await api<SavedFilter>('/api/news/window/filters', {
        method: 'POST',
        body: JSON.stringify({ name: filterName, query }),
      });
      setFilters((current) => [...current, saved]);
      setFilterName('');
      workspace.current?.querySelector('details.wire-save')?.removeAttribute('open');
      addToast('筛选已保存', 'success');
    } catch (cause) {
      addToast(cause instanceof Error ? cause.message : '保存失败', 'error');
    }
  }

  async function removeFilter(id: string) {
    try {
      await api(`/api/news/window/filters/${encodeURIComponent(id)}`, {
        method: 'DELETE',
      });
      setFilters((current) => current.filter((item) => item.id !== id));
    } catch (cause) {
      addToast(cause instanceof Error ? cause.message : '删除失败', 'error');
    }
  }

  async function refreshSources() {
    setSyncing(true);
    try {
      const accepted = await api<boolean>('/api/news/refresh', {
        method: 'POST',
      });
      addToast(accepted ? '已开始后台同步，新资讯到达后会提示' : '后台正在同步，请稍候', 'info');
    } catch (cause) {
      addToast(cause instanceof Error ? cause.message : '同步提交失败', 'error');
    } finally {
      setSyncing(false);
    }
  }

  async function saveMajorEvent(item: NewsReport) {
    try {
      await api('/api/major-events', { method: 'POST', body: JSON.stringify({
        originType: 'NEWS_ITEM', originKey: item.id,
        occurredDate: (item.publishedAt ?? item.firstSeenAt).slice(0, 10),
      }) });
      setSavedItems((current) => new Set(current).add(item.id));
      addToast('已记入大事记', 'success');
    } catch (cause) {
      addToast(cause instanceof Error ? cause.message : '记入大事记失败', 'error');
    }
  }

  const channel = query.channel ?? 'ALL';
  const switchChannel = (next: NewsQuery['channel']) => {
    const kind = next === 'ANNOUNCEMENTS' && draft.kind === 'FLASH' ? 'ALL' : draft.kind;
    apply({ ...draft, channel: next, kind });
  };
  const jumpToList = () => {
    const node = workspace.current?.querySelector('.wire-main');
    if (node && node.getBoundingClientRect().top < 0) {
      node.scrollIntoView?.({ block: 'start' });
    }
  };
  const turnPage = (offset: number) => {
    if (page) {
      jumpToList();
      setQuery({ ...query, page: page.page + offset, asOfSequence: page.asOfSequence, asOfTime: page.asOfTime });
    }
  };

  return (
    <section ref={workspace} className={`wire${compact ? ' wire-compact' : ''}`} aria-label="市场资讯">
      <header className="wire-bar">
        <h1><i />市场正在发生</h1>
        <span className="wire-stamp">{page?.asOfTime ? `查询时间 ${dateTime(page.asOfTime)}` : '正在读取资讯'}</span>
        <NewsSourceHealth sources={page?.sourceHealth} />
        <button type="button" aria-label="刷新资讯" disabled={syncing} onClick={() => void refreshSources()}>
          {syncing ? '提交中…' : '↻ 立即刷新'}
        </button>
        <button type="button" onClick={onOpenMajorEvents}>大事记 ↗</button>
      </header>

      <form className="wire-controls" onSubmit={event => {
        event.preventDefault();
        event.currentTarget.querySelector('details.wire-more')?.removeAttribute('open');
        apply(draft);
      }}>
        <div className="wire-tools">
          <nav aria-label="资讯频道">
            {([['WIRE', '资讯流'], ['ANNOUNCEMENTS', '公司公告'], ['ALL', '全部报道']] as const).map(([key, label]) =>
              <button type="button" key={key} aria-label={label} aria-pressed={channel === key} onClick={() => switchChannel(key)}>
                {label}<small>{page?.channelCounts?.[key]}</small>
              </button>)}
          </nav>
          <label className="wire-search">
            <input type="search" aria-label="搜索资讯" value={draft.query} placeholder="搜索公司、行业或事件"
              maxLength={100} onChange={event => setDraft({ ...draft, query: event.target.value })} />
            <button type="submit">检索</button>
          </label>
          <select aria-label="资讯时间范围" value={draft.hours}
            onChange={event => apply({ ...draft, hours: Number(event.target.value) })}>
            {[6, 12, 24, 36].map(value => <option key={value} value={value}>最近 {value} 小时</option>)}
          </select>
          <select aria-label="资讯来源" value={draft.source} onChange={event => apply({ ...draft, source: event.target.value })}>
            <option value="ALL">全部来源</option>
            {[...new Set([...(page?.sources ?? []), draft.source])].filter(name => name !== 'ALL')
              .map(name => <option key={name} value={name}>{name}</option>)}
          </select>
          <details className="wire-more">
            <summary>更多筛选{query.exclude || query.kind !== 'ALL' || query.unreadOnly ? ' •' : ''}</summary>
            <div className="wire-pop">
              <label>排除词<input value={draft.exclude} placeholder="不包含的关键词" maxLength={100}
                onChange={event => setDraft({ ...draft, exclude: event.target.value })} /></label>
              <label>报道类型<select aria-label="报道类型" value={draft.kind} onChange={event => apply({ ...draft, kind: event.target.value })}>
                <option value="ALL">全部内容</option><option value="FLASH" disabled={channel === 'ANNOUNCEMENTS'}>实时快讯</option><option value="ARTICLE">要闻与公告</option>
              </select></label>
              <label><input type="checkbox" checked={draft.unreadOnly}
                onChange={event => apply({ ...draft, unreadOnly: event.target.checked })} />只看未读</label>
              <button type="submit">应用筛选</button>
            </div>
          </details>
        </div>
        <div className="wire-categories">
          <nav aria-label="资讯分类">
            {[{ code: 'ALL', name: '全部' }, ...categories, { code: 'UNCLASSIFIED', name: '未归类' }].map(category => (
              <button type="button" key={category.code} aria-pressed={query.category === category.code}
                onClick={() => apply({ ...draft, category: category.code })}>
                {category.name}<small>{page?.categoryCounts?.[category.code] ?? (page ? 0 : '–')}</small>
              </button>
            ))}
          </nav>
          <button type="button" className="wire-reset" onClick={() => apply(initialQuery)}>重置</button>
          <details className="wire-save">
            <summary>保存当前筛选</summary>
            <div className="wire-pop">
              <input aria-label="筛选名称" placeholder="例如 芯片订单" maxLength={40}
                value={filterName} onChange={event => setFilterName(event.target.value)} />
              <button type="button" disabled={!filterName.trim()} onClick={() => void saveFilter()}>保存</button>
            </div>
          </details>
        </div>
      </form>
      {filters.length > 0 && <div className="wire-saved">
        <span>我的筛选</span>
        {filters.map(filter => <span key={filter.id}>
          <button type="button" onClick={() => apply({ ...initialQuery, channel: 'ALL', ...filter.query })}>
            {filter.name}{filter.unreadCount ? <b aria-label={`${filter.unreadCount} 条未读`}>{filter.unreadCount}</b> : null}
          </button>
          <button type="button" aria-label={`删除筛选：${filter.name}`} onClick={() => void removeFilter(filter.id)}>×</button>
        </span>)}
      </div>}
      {error && <div className="news-window-error" role="alert">{error}<button type="button" onClick={() => void load(query)}>重试</button></div>}
      <div className="wire-columns">
        <section className="wire-main" aria-label="资讯列表">
          <header className="wire-list-head">
            <select aria-label="资讯排序" value={query.priorityOrder ? 'priority' : 'time'}
              onChange={event => apply({ ...draft, priorityOrder: event.target.value === 'priority' })}>
              <option value="time">最新发布在前</option><option value="priority">优先级从高到低</option>
            </select>
            <label><input type="checkbox" checked={draft.groupEvents !== false}
              onChange={event => apply({ ...draft, groupEvents: event.target.checked })} />合并同事件报道</label>
            <button type="button" aria-pressed={compact} onClick={() => setCompact(!compact)}>{compact ? '舒适阅读' : '紧凑阅读'}</button>
            <nav aria-label="资讯分页">
              {page && <span>共 {page.total} 条 · 第 {page.page + 1} / {Math.max(1, Math.ceil(page.total / page.size))} 页</span>}
              <button type="button" aria-label="上一页" disabled={loading || !page || page.page === 0} onClick={() => turnPage(-1)}>‹</button>
              <button type="button" aria-label="下一页" disabled={loading || !page || (page.page + 1) * page.size >= page.total}
                onClick={() => turnPage(1)}>›</button>
            </nav>
            {pending && <button type="button" className="wire-notice" onClick={() => { jumpToList(); apply(query); }}>有新报道或内容更新，点击查看</button>}
          </header>
          {loading && !page ? <p className="wire-empty" role="status">正在读取资讯…</p> : page &&
            <NewsFeed page={page} query={query} loading={loading} onOpen={setSelected} saved={savedItems} onSave={saveMajorEvent} />}
        </section>
        <NewsHighlights page={page} priorityOrder={query.priorityOrder} onOpen={setSelected} />
      </div>
      {selected ? (
        <NewsReportDrawer
          key={selected.id}
          item={selected}
          categories={categories}
          onClose={() => setSelected(undefined)}
          onOpen={setSelected}
          onRead={markRead}
          onChanged={() => void load(query)}
          addToast={addToast}
        />
      ) : null}
    </section>
  );
}

// 新的首页可以因旧稿过期、排序衰减或已读过滤而变化，这些情况不应打断阅读。
function hasNewReports(before: NewsPage, next: NewsPage) {
  // 主列表可以逐条查看原稿，右栏始终合并，二者的报道数要分别比较。
  return hasUpdates(before.items, next.items, before.asOfSequence)
    || hasUpdates(before.highlights ?? [], next.highlights ?? [], before.asOfSequence);
}

function hasUpdates(previous: NewsReport[], incoming: NewsReport[], asOfSequence: number) {
  const seen = new Map(previous.map(item => [item.id, item]));
  return incoming.some(item => {
    const prior = seen.get(item.id);
    if (!prior) {
      return item.arrivalSequence == null || item.arrivalSequence > asOfSequence;
    }
    return item.contentVersion > prior.contentVersion
      || (item.mergedReportCount ?? 1) > (prior.mergedReportCount ?? 1)
      || (item.coverageSources ?? 1) > (prior.coverageSources ?? 1)
      || item.members?.some(member => prior.members?.some(old => old.id === member.id && member.contentVersion > old.contentVersion));
  });
}
