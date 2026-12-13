import type { RefObject } from 'react';
import { dateTime, signed, subtypeLabels } from './reactionTypes';
import type { ReactionStockPage, ReactionStockSummary } from './reactionTypes';

function eventTone(subtype?: string | null) {
  if (subtype?.startsWith('EARNINGS')) {
    return 'earnings';
  }
  if (subtype?.startsWith('CONTRACT')) {
    return 'contract';
  }
  if (subtype?.startsWith('REPURCHASE')) {
    return 'repurchase';
  }
  return 'operating';
}

function exchangeCode(code: string) {
  const parts = code.split('.');
  return parts.length > 1 ? parts[1].toLowerCase() : 'cn';
}

export function ReactionStockDirectory({
  data,
  loading,
  failed,
  trackingOnly,
  listRef,
  onOpenStock,
  onOpenNews,
}: {
  data?: ReactionStockPage;
  loading: boolean;
  failed: boolean;
  trackingOnly: boolean;
  listRef: RefObject<HTMLDivElement>;
  onOpenStock: (stock: ReactionStockSummary) => void;
  onOpenNews?: (query: string) => void;
}) {
  const match = data?.matchedStock;
  return (
    <div className="reaction-stock-directory" ref={listRef} aria-busy={loading}>
      {loading ? (
        <div className="reaction-stock-skeleton-grid" role="status" aria-label="正在读取股票…">
          <p className="sr-only">正在读取股票…</p>
          {[1, 2, 3, 4, 5, 6].map((idx) => (
            <div key={idx} className="reaction-stock-skeleton" aria-hidden="true" />
          ))}
        </div>
      ) : data?.items.length ? (
        <div className="reaction-stock-cards">
          {data.items.map((stock) => {
            const tone = eventTone(stock.latestSubtype);
            const active = stock.trackingCount > 0;
            return (
              <button
                key={stock.code}
                type="button"
                className={`reaction-stock-card${active ? ' is-active' : ''}`}
                data-tone={tone}
                onClick={() => onOpenStock(stock)}
              >
                <div className="reaction-stock-card-top">
                  <span className="reaction-stock-identity">
                    <span className="reaction-stock-name-row">
                      {active && <i className="reaction-stock-live-dot" aria-hidden="true" />}
                      <strong>{stock.name || stock.code}</strong>
                    </span>
                    {stock.name && (
                      <small className={`reaction-stock-ticker is-${exchangeCode(stock.code)}`}>{stock.code}</small>
                    )}
                  </span>
                  <span className="reaction-stock-counts">
                    <span className="reaction-stock-pill" data-active={active}>
                      跟踪中 <b>{stock.trackingCount}</b>
                    </span>
                    <span className="reaction-stock-pill">
                      历史案例 <b>{stock.historyCount}</b>
                    </span>
                    <svg className="reaction-browser-row-arrow" aria-hidden="true" viewBox="0 0 16 16" fill="none">
                      <path d="m6 3 5 5-5 5" />
                    </svg>
                  </span>
                </div>

                <div className="reaction-stock-latest" data-tone={tone}>
                  <span className="reaction-browser-meta">
                    <span className="reaction-browser-event-type" data-tone={tone}>
                      {subtypeLabels[stock.latestSubtype || ''] || '事件观察'}
                    </span>
                    {stock.latestPublishedAt && (
                      <time dateTime={stock.latestPublishedAt}>{dateTime(stock.latestPublishedAt)}</time>
                    )}
                  </span>
                  <span className="io-role" title={stock.relationNote}>
                    {stock.latestSubtype === 'POLICY_BUSINESS_SCOPE' ? '业务范围关联' : stock.relationNote?.split('；')[0]}
                    <b>{stock.failed ? '行情异常' : stock.relativePp != null ? 'T+' + stock.sessions + ' · ' + signed(stock.relativePp, ' pp') : '暂无反应数据'}</b>
                  </span>
                  <strong title={stock.latestTitle}>{stock.latestTitle}</strong>
                </div>
              </button>
            );
          })}
        </div>
      ) : failed ? null : (
        <div className="reaction-empty reaction-stock-empty">
          <h4>{match ? `${match.name || match.code}暂无观察案例` : '没有符合条件的股票'}</h4>
          <p>
            {match
              ? `${match.code} · 可以在实时资讯中查看最近报道。`
              : trackingOnly
                ? '可以取消「仅看有跟踪事件」查看已有历史案例的股票。'
                : '可尝试其他股票简称或代码。'}
          </p>
          {match && onOpenNews && (
            <button
              type="button"
              className="reaction-stock-back"
              onClick={() => onOpenNews(match.name || match.code.split('.')[0])}
            >
              搜索实时资讯 →
            </button>
          )}
        </div>
      )}
    </div>
  );
}
