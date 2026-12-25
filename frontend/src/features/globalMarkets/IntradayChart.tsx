import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import { MarketChart } from './MarketChart';
import { price, signed, stamp, type Instrument } from './markets';

type Data = { source: string; window: string; points: Record<string, number> };

export function IntradayChart({ asset, revision }: { asset: Instrument; revision: number }) {
  const [data, setData] = useState<Data>();
  const [error, setError] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    let timer: number;
    async function update() {
      try {
        const result = await api<Data>(`/api/global-markets/${asset.id}/intraday`, { signal: controller.signal });
        if (!controller.signal.aborted) {
          setData(result);
          setError('');
        }
      } catch (e) {
        if (!controller.signal.aborted) {
          setError(e instanceof Error ? e.message : '分时刷新失败');
        }
      } finally {
        if (!controller.signal.aborted) {
          timer = window.setTimeout(update, 30000);
        }
      }
    }
    void update();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [asset.id, revision]);

  const points = Object.entries(data?.points ?? {})
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([day, value]) => ({ day, value }));

  const firstVal = points.length ? points[0].value : undefined;
  const lastVal = points.length ? points[points.length - 1].value : undefined;
  const highVal = points.length ? Math.max(...points.map((p) => p.value)) : undefined;
  const lowVal = points.length ? Math.min(...points.map((p) => p.value)) : undefined;
  const ampPct = firstVal && firstVal > 0 && highVal !== undefined && lowVal !== undefined
    ? ((highVal - lowVal) / firstVal) * 100
    : undefined;
  const sessionPct = firstVal && firstVal > 0 && lastVal !== undefined
    ? ((lastVal / firstVal) - 1) * 100
    : undefined;

  return (
    <>
      {points.length > 0 && data ? (
        <>
          <div className="gm-intraday-stats" aria-label="分时统计">
            <div>
              <span>时段首点</span>
              <strong>{firstVal !== undefined ? price(firstVal) : '—'}</strong>
            </div>
            <div>
              <span>时段最高</span>
              <strong className="gm-up">{highVal !== undefined ? price(highVal) : '—'}</strong>
            </div>
            <div>
              <span>时段最低</span>
              <strong className="gm-down">{lowVal !== undefined ? price(lowVal) : '—'}</strong>
            </div>
            <div>
              <span>时段振幅</span>
              <strong>{ampPct !== undefined ? `${ampPct.toFixed(2)}%` : '—'}</strong>
            </div>
            <div>
              <span>较首点变动</span>
              <strong className={sessionPct === undefined ? '' : sessionPct >= 0 ? 'gm-up' : 'gm-down'}>
                {sessionPct !== undefined ? `${signed(sessionPct)}%` : '—'}
              </strong>
            </div>
          </div>
          <MarketChart lines={[{ asset, points }]} percent={false} intraday referenceLine={firstVal} />
          <footer className="gm-foot">
            {data.source} · {data.window} · 最新数据 {stamp(points[points.length - 1].day)} 北京时间 · 每 30 秒刷新
          </footer>
        </>
      ) : (
        <p className="gm-nochart">{error || '正在读取分时行情…'}</p>
      )}
      {points.length > 0 && error && <p role="status" className="gm-note">刷新失败，显示上次分时数据</p>}
    </>
  );
}
