import { useEffect, useRef, useState } from 'react';
import { api } from '../../shared/api/client';

type Feed<T> = { data?: T; pending: boolean; error?: string };
export function useFeed<T>(path: string, revision: number, active: boolean): Feed<T> {
  const loaded = useRef<number>();
  const [feed, setFeed] = useState<Feed<T>>({ pending: true });
  useEffect(() => {
    if (!active || loaded.current === revision) {
      return;
    }
    const controller = new AbortController();
    setFeed(previous => ({ pending: true, data: previous.data }));
    const { signal } = controller;
    queueMicrotask(async () => {
      if (signal.aborted) {
        return;
      }
      try {
        const data = await api<T>('/api/discoveries/' + path, { signal });
        if (!signal.aborted) {
          loaded.current = revision;
          setFeed({ pending: false, data });
        }
      } catch (error) {
        if (!signal.aborted) {
          const message = error instanceof Error ? error.message : '读取失败';
          setFeed(previous => ({ data: previous.data, pending: false, error: message }));
        }
      }
    });
    return () => controller.abort();
  }, [path, revision, active]);
  return active ? feed : { pending: false, data: loaded.current === revision ? feed.data : undefined };
}
