import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';

export function useStudyReport<T>(body: string, settled?: string) {
  const [attempt, retry] = useState(0);
  const key = JSON.stringify([body, settled, attempt]);
  const [result, set] = useState<{ key: string; data?: T; error?: string }>();
  useEffect(() => {
    const controller = new AbortController();
    api<T>('/api/quant/paper/versions/desk-studies', { method: 'POST', signal: controller.signal, body })
      .then(data => {
        if (!controller.signal.aborted) {
          set({ key, data });
        }
      })
      .catch(error => {
        if (!controller.signal.aborted) {
          set({ key, error: String(error) });
        }
      });
    return () => controller.abort();
  }, [body, key]);
  return { ...(result?.key === key ? result : undefined), refresh: () => retry(n => n + 1) };
}

export function StudyUnavailable({ error, retry }: { error?: string; retry: () => void }) {
  return <div className="mx-notice" role="status">
    {error ? <>{error}<button type="button" onClick={retry}>重试</button></> : '正在核对收盘、成交与持仓…'}
  </div>;
}
