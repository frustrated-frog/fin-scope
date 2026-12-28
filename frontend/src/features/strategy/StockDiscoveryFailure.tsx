import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import type { StockDiscoveryArchiveSummary, StockDiscoveryStatus } from './quantTypes';

type Archive = StockDiscoveryArchiveSummary | { status: 'UNAVAILABLE' };

function validate(summary: StockDiscoveryArchiveSummary, day: string): Archive {
  if (summary.asOfDate !== day) {
    return { status: 'MISMATCH', asOfDate: day };
  }
  if (!['AVAILABLE', 'MISSING', 'INVALID', 'MISMATCH'].includes(summary.status)) {
    return { status: 'INVALID', asOfDate: day };
  }
  if (summary.status === 'AVAILABLE') {
    const counts = [summary.quantifiedCount, summary.deepReviewCount, summary.finalCount];
    if (!counts.every(n => Number.isSafeInteger(n) && n >= 0) || !summary.retrievedAt
        || summary.finalCount > summary.deepReviewCount || summary.deepReviewCount > summary.quantifiedCount) {
      return { status: 'INVALID', asOfDate: day };
    }
  }
  return summary;
}

function ArchiveLine({ status }: { status: StockDiscoveryStatus }) {
  const [result, setResult] = useState<Archive>();
  const complete = result?.status === 'AVAILABLE';
  useEffect(() => {
    const { runId, businessDate } = status;
    if (complete || !runId || !businessDate) {
      return;
    }
    const controller = new AbortController();
    void api<StockDiscoveryArchiveSummary>(`/api/quant/stock-discoveries/runs/${runId}/archive-summary`, {
      signal: controller.signal, cache: 'no-store'
    }).then(response => {
      if (!controller.signal.aborted) {
        setResult(validate(response, businessDate));
      }
    }).catch(() => {
      if (!controller.signal.aborted) {
        setResult({ status: 'UNAVAILABLE' });
      }
    });
    return () => controller.abort();
  }, [status, complete]);

  if (result?.status === 'AVAILABLE') {
    return <div className="discovery-archive-line">
      <span>当日首份研究存档 <time>{result.retrievedAt.replace('T', ' ').slice(0, 19)}</time></span>
      <span>完成量化 <b>{result.quantifiedCount}</b> 只</span>
      <span>深度复核 <b>{result.deepReviewCount}</b> 只</span>
      <span>存档入选 <b>{result.finalCount}</b> 只</span>
      <span>仅供核对，未计入正式结果。</span>
    </div>;
  }
  const reasons = {
    MISSING: '尚未找到当日研究存档。',
    INVALID: '存档内容未通过校验，无法确认数量。',
    MISMATCH: '存档日期、策略版本或预算不符，未引用数量。',
    UNAVAILABLE: '研究存档暂时无法读取，下次更新时再核对。'
  };
  return <div className="discovery-archive-line">{result ? reasons[result.status] : '正在核对当日研究存档…'}</div>;
}

export function StockDiscoveryFailure({ status }: { status: StockDiscoveryStatus }) {
  const { runId, businessDate, attemptCount, retryPending, deliveryStatus } = status;
  const next = status.nextScheduledAt?.replace('T', ' ').replace(/(:\d\d):00(?=\+|$)/, '$1').replace(/\+08:00$/, '（上海时间）');
  return <section className="discovery-batch-issue" aria-label="最新批次执行记录" aria-live="polite">
    <div className="discovery-batch-status">
      {businessDate && <time>{businessDate}</time>}
      <strong>正式任务失败</strong>
      <span>{deliveryStatus === 'DELIVERED' ? '任务已送达' : deliveryStatus === 'PENDING' ? '等待投递' : '投递状态未知'}</span>
      {attemptCount != null && <span>已尝试 {attemptCount} 次</span>}
      <span>{retryPending == null ? '重试状态未知' : retryPending ? '系统会自动重试' : '本批次不再自动重试'}</span>
      {next && <span className="discovery-next-run">下次自动调度 <time dateTime={status.nextScheduledAt}>{next}</time></span>}
    </div>
    <p>{status.errorMessage || '本批次没有生成正式结果。'}</p>
    {runId != null && runId > 0 && businessDate && <ArchiveLine key={`${runId}-${businessDate}-${attemptCount}`} status={status} />}
  </section>;
}
