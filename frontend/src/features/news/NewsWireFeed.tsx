import { dateTime } from '../investment-observation/reactionTypes';
import type { NewsMember, NewsPage, NewsQuery, NewsReport, NewsSelection } from './newsWindowTypes';

const sourceNames: Record<string, string> = {
  CLS_NEWS_FLASH: '财联社快讯', THS_NEWS_FLASH: '同花顺快讯',
  EASTMONEY_NEWS_FLASH: '东方财富快讯', THS_NEWS_DIGEST: '同花顺要闻',
};
const statuses: Record<string, string> = {
  HEALTHY: '抓取成功', DEGRADED: '保留旧资讯', UNAVAILABLE: '暂不可用', WAITING: '等待同步',
};
const relations = { NEW_EVENT: '首报', SAME_EVENT: '同事件', PROGRESS: '新进展', DUPLICATE: '转载',
  CONFLICT: '存在分歧', RELATED: '相关' };
const stamp = (item: NewsMember) => dateTime(item.publishedAt || item.firstSeenAt);
const channels = (item: NewsReport) => item.providerCode === 'EASTMONEY_ANNOUNCEMENT' ? '公告'
  : item.kind === 'ARTICLE' ? '要闻' : '快讯';

export function NewsSourceHealth({ sources }: { sources: NewsPage['sourceHealth'] }) {
  if (!sources?.length) {
    return <span className="wire-health">渠道状态待确认</span>;
  }
  const quiet = sources.filter(item => (item.publicationAgeMinutes ?? 0) >= 60).length;
  const unknown = sources.filter(item => !item.latestPublishedAt).length;
  return <details className="wire-health">
    <summary>
      <span>来源同步 {sources.filter(item => item.status === 'HEALTHY').length}/{sources.length}</span>
      {quiet > 0 && <em> · {quiet} 个渠道近 1 小时无新稿</em>}
      {unknown > 0 && <em>{unknown} 个发布时间未知</em>}
    </summary>
    <div className="wire-pop">
      <table aria-label="资讯渠道状态">
        <thead><tr><th>快讯与要闻</th><th>同步状态</th><th>最近成功</th><th>快照最新发布</th></tr></thead>
        <tbody>{sources.map(item => <tr key={item.providerCode}>
          <th>{sourceNames[item.providerCode] ?? item.providerCode}</th>
          <td title={item.lastAttemptAt && `最近尝试 ${dateTime(item.lastAttemptAt)}`}>{statuses[item.status] ?? '未知'}</td>
          <td>{item.lastSuccessAt ? dateTime(item.lastSuccessAt).slice(5) : '暂无'}</td>
          <td data-quiet={(item.publicationAgeMinutes ?? 0) >= 60 || item.sourceWarning}>
            {item.latestPublishedAt ? dateTime(item.latestPublishedAt) : '时间未知'}{item.sourceWarning ? ' · 待核对' : ''}
          </td>
        </tr>)}</tbody>
      </table>
      <p>抓取成功仅表示渠道返回了有效内容。低频时段也可能长时间无新稿。公司公告另行同步。</p>
    </div>
  </details>;
}

function highlight(text: string, query: string) {
  const offset = query ? text.toLocaleLowerCase().indexOf(query.toLocaleLowerCase()) : -1;
  if (offset < 0) {
    return text;
  }
  return <>{text.slice(0, offset)}<mark>{text.slice(offset, offset + query.length)}</mark>{text.slice(offset + query.length)}</>;
}

function excerpt(item: NewsReport) {
  const content = item.content.trim();
  const prefix = `【${item.title}】`;
  if (content.startsWith(prefix)) {
    return content.slice(prefix.length).trim();
  }
  return content === item.title ? '' : content;
}

function scoreNote(item: NewsReport) {
  if (item.priorityBase == null) {
    return '综合内容重要性、媒体覆盖和进展时间';
  }
  return `基础 ${item.priorityBase} + 覆盖与进展 ${item.coverageBonus ?? 0}（封顶 100）− 时间衰减 ${item.agePenalty ?? 0} · 计时起点 ${dateTime(item.meaningfulAt)}`;
}

type Open = (item: NewsSelection) => void;

function Members({ item, onOpen }: { item: NewsReport; onOpen: Open }) {
  if ((item.mergedReportCount ?? 1) <= 1) {
    return null;
  }
  const label = `合并 ${item.mergedReportCount} 条报道`;
  if (!item.members?.length) {
    return <span>{label}</span>;
  }
  return <details className="wire-members">
    <summary>{label}</summary>
    <div>
      <p>{item.sameHeadline ? '多家媒体在两小时内发布同一标题' : '当前筛选范围内的同事件报道'} · 按时间排列</p>
      {item.members.map(row => <button key={row.id} type="button" onClick={() => onOpen(row)}>
        <time>{stamp(row).slice(5)}</time><b>{row.sourceName}</b>
        <small>{item.sameHeadline ? '同标题' : row.relation ? relations[row.relation] : '报道'}</small>
        <span>{row.title}</span>
      </button>)}
    </div>
  </details>;
}

export function NewsFeed({ page, query, loading, onOpen, saved, onSave }: {
  page: NewsPage; query: NewsQuery; loading: boolean; onOpen: Open;
  saved: Set<string>; onSave: (item: NewsReport) => Promise<void>;
}) {
  if (!page.items.length) {
    return <p className="wire-empty">当前条件下暂无报道。可重置筛选，或切换到全部报道后重新检索。</p>;
  }
  return <div className="wire-feed" role="feed" aria-label="实时资讯时间线" aria-busy={loading}>
    {page.items.map(item => {
      const summary = excerpt(item);
      const when = stamp(item);
      return <article key={item.id} data-unread={item.unread}>
        <time dateTime={item.publishedAt ?? item.firstSeenAt} title={item.publishedAt ? '发布时间' : '首次收录时间'}>
          {when.slice(11, 16)}<small>{when.slice(5, 10)}{!item.publishedAt && ' 收录'}</small>
        </time>
        <div className="wire-story">
          <div className="wire-byline">
            <strong>{item.sourceName}</strong><span>{channels(item)}</span>
            <span>{item.categoryName ?? '未归类'}</span>
            {(item.coverageSources ?? 0) > 1 && <span>{item.coverageSources} 家媒体报道</span>}
            {item.contentVersion > 1 && <span>原文更新 · v{item.contentVersion}</span>}
            {item.eventPriority != null && <span className="wire-score" title={scoreNote(item)}>优先级 {item.eventPriority}</span>}
          </div>
          <button type="button" className="wire-read" aria-label={`阅读资讯：${item.title}`} onClick={() => onOpen(item)}>
            <h3>{highlight(item.title, query.query)}</h3>
            {summary && <p>{highlight(summary, query.query)}</p>}
          </button>
          <div className="wire-actions">
            <Members item={item} onOpen={onOpen} />
            <button type="button" disabled={saved.has(item.id)} aria-label={`记入大事记：${item.title}`}
              onClick={() => void onSave(item)}>{saved.has(item.id) ? '✓ 已记入大事记' : '＋ 记入大事记'}</button>
            <button type="button" onClick={() => onOpen(item)}>查看详情 ↗</button>
          </div>
        </div>
      </article>;
    })}
  </div>;
}

export function NewsHighlights({ page, priorityOrder, onOpen }: { page?: NewsPage; priorityOrder?: boolean; onOpen: Open }) {
  const title = priorityOrder ? '最新动态' : '重点事件';
  return <aside className="wire-highlights" aria-label={title}>
    <header><h2>{title}</h2><span>全窗口 · 按{priorityOrder ? '时间' : '优先级'}</span></header>
    <ol>{page?.highlights?.map(item => <li key={item.id}>
      <button type="button" onClick={() => onOpen(item)} title={scoreNote(item)}>
        <strong>{item.title}</strong>
        <span><time>{stamp(item).slice(5)}</time>{item.sourceName}
          {(item.coverageSources ?? 0) > 1 && <small>{item.coverageSources} 家媒体</small>}
          <b>{item.eventPriority} 分</b></span>
        <i aria-hidden="true" style={{ width: `${item.eventPriority ?? 0}%` }} />
      </button>
    </li>)}</ol>
    {!page?.highlights?.length && <p className="wire-empty">{page ? '暂无可对照的事件' : '正在读取…'}</p>}
    <details><summary>如何聚合和排序</summary>
      <p>右栏始终按事件归并，显示当前筛选下最多 8 条。资讯流包含媒体快讯和要闻，公司公告独立成组。全部报道会跨频道合并，数量可能小于两者之和。</p>
      <p>基础分叠加多家媒体和实质进展加分，上限 100 分。自首发或实质进展起，每半小时减 1 分，最多减 80 分。转载不重置进展时间。悬停分数查看明细。</p>
    </details>
  </aside>;
}
