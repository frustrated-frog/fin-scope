import { useEffect, useRef, useState } from 'react';
import { minute, useLiveData, type Panel } from './live';

export const views = ['行情矩阵', '背离探测', '成交迁移', '异动追踪', '消息联动', '历史异常'] as const;
export type View = typeof views[number];
export type NewsFocus = { code: string; name: string; minute: number };
export type Context = {
  panel: Panel;
  open: (code: string, at?: number) => void;
  sync: () => void;
  inspect: (focus: NewsFocus) => void;
};
type Response<T> = { day: string; asOf: string; sampledAt: string; value: T };

export function useAnalysis<T>({ panel, sync }: Context, name: string, extra = '', revision = 0) {
  const [rev, setRev] = useState(0);
  const path = '/' + name + '?span=' + panel.span + '&minute=' + minute(panel.asOf!) + extra;
  const { data, error } = useLiveData<Response<T>>(path, panel.sampledAt + '/' + rev + '/' + revision);
  const requested = useRef('');
  useEffect(() => {
    if (data && data.day === panel.day && data.asOf === panel.asOf &&
        data.sampledAt > panel.sampledAt && requested.current !== data.sampledAt) {
      requested.current = data.sampledAt;
      sync();
    }
  }, [data, panel, sync]);
  if (!error && data && data.day === panel.day && data.asOf === panel.asOf && data.sampledAt === panel.sampledAt) {
    return { value: data.value };
  }
  const message = error || (data && '行情批次已变化，请重新对齐。');
  return { pending: <div className="ml-empty">{message || '正在对齐分时…'} {message &&
    <button onClick={() => { sync(); setRev(r => r + 1); }}>重新读取</button>}</div> };
}

export const share = (value: number) => value.toFixed(2) + '%';
export const signed = (value: number) => (value > 0 ? '+' : '') + value;
