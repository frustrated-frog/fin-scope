import { api, ApiError } from '../../shared/api/client';

export type HorizonSection = 'overview' | 'earlier' | 'quality' | 'archive';

type ReportQuery =
  | { mode: 'longHorizon'; horizonSection: HorizonSection }
  | { mode: 'longHorizonIncome' }
  | { mode: 'longHorizonEarnings' }
  | { mode: 'longHorizonFactors' }
  | { mode: 'alphaRegistry' }
  | { mode: 'alphaResearch'; date?: string; researchJob?: number }
  | { mode: 'minuteSources'; date?: string }
  | { mode: 'minuteExecution'; date?: string; checkThrough?: string };

function retryDelay(signal: AbortSignal) {
  return new Promise<void>(resolve => {
    function finish() {
      window.clearTimeout(timer);
      signal.removeEventListener('abort', finish);
      resolve();
    }
    const timer = window.setTimeout(finish, 1000);
    signal.addEventListener('abort', finish, { once: true });
  });
}

export async function readAlphaReport<T>(query: ReportQuery, signal: AbortSignal) {
  // Let a discarded effect cancel before starting work on the server.
  await Promise.resolve();
  signal.throwIfAborted();
  const body = JSON.stringify({ ...query, version: 1 });
  const read = () => api<T>('/api/quant/paper/versions/desk-studies', { method: 'POST', body, signal });
  try {
    return await read();
  } catch (error) {
    if (signal.aborted || !(error instanceof ApiError) || ![0, 502, 503, 504].includes(error.status)) {
      throw error;
    }
    await retryDelay(signal);
    signal.throwIfAborted();
    return read();
  }
}
