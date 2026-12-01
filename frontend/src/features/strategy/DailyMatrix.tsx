import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import { Panel } from './DeskStudy';
import './DailyMatrix.css';

interface Feature {
  key: string;
  label: string;
  unit: '%' | '倍';
  count: number;
}
interface Stock {
  code: string;
  name: string | null;
  sectors: string[];
  price: number | null;
  values: Record<string, number | null>;
}
interface Matrix {
  day: string | null;
  availableAt: string | null;
  timeline: { day: string; count: number }[];
  fields: Feature[];
  rows: Stock[];
}
const pageSize = 16;
const display = (n: number | null | undefined, unit: string) =>
  n == null ? '—' : (unit === '%' ? n * 100 : n).toFixed(2) + unit;
const tone = (n: number | null, key: string) =>
  n == null || !['return_1', 'momentum_5', 'relative_momentum_20', 'momentum_60'].includes(key)
    ? undefined
    : n > 0
      ? 'dm-up'
      : n < 0
        ? 'dm-down'
        : undefined;

export function DailyMatrix({
  openStock,
  initialDay = '',
  onDay,
  openResearch,
  market = 'ALL',
  onMarket,
}: {
  market?: string;
  onMarket?: (market: string) => void;
  openStock: (code: string) => void;
  initialDay?: string;
  onDay?: (day: string) => void;
  openResearch?: (day: string) => void;
}) {
  const [day, pickDay] = useState(initialDay);
  const [data, setData] = useState<Matrix>();
  const [error, setError] = useState('');
  const [revision, retry] = useState(0);
  const [loading, setLoading] = useState(true);
  const [sort, setSort] = useState('relative_momentum_20');
  const [desc, descending] = useState(true);
  const [search, find] = useState('');
  const [page, paginate] = useState(0);

  useEffect(() => {
    let active = true;
    setError('');
    setLoading(true);
    api<Matrix>('/api/quant/paper/versions/daily-matrix', {
      method: 'POST',
      body: JSON.stringify(day ? { day } : {}),
    })
      .then((next) => {
        if (active) {
          setData(next);
        }
      })
      .catch((e) => {
        if (active) {
          setError(e.message);
          setData(undefined);
        }
      })
      .finally(() => {
        if (active) {
          setLoading(false);
        }
      });
    return () => {
      active = false;
    };
  }, [day, revision]);

  function changeDay(value: string) {
    pickDay(value);
    onDay?.(value);
    paginate(0);
  }
  if (error) {
    return (
      <div role="alert" className="desk-study ds-controls">
        {error}
        <button onClick={() => retry(revision + 1)}>重试</button>
      </div>
    );
  }
  if (!data) {
    return <p className="ds-note">正在读取日频归档…</p>;
  }
  const { timeline } = data;
  const rows = data.rows.filter(
    (row) => market === 'ALL' || (market === 'SH' ? /^6/ : /^[03]/).test(row.code),
  );
  const fields =
    market === 'ALL'
      ? data.fields
      : data.fields.map((field) => ({
          ...field,
          count: rows.filter((row) => row.values[field.key] != null).length,
        }));
  if (!timeline.length) {
    return <p className="ds-note">归档中尚无已发布的日频截面。</p>;
  }

  const key = search.trim().toLowerCase();
  const filtered = rows
    .filter((r) => [r.name, r.code, ...r.sectors].some((x) => x?.toLowerCase().includes(key)))
    .sort((a, b) => {
      const x = a.values[sort],
        y = b.values[sort];
      if (x == null || y == null) {
        return Number(x == null) - Number(y == null) || a.code.localeCompare(b.code);
      }
      return (desc ? y - x : x - y) || a.code.localeCompare(b.code);
    });
  const lastPage = Math.max(0, Math.ceil(filtered.length / pageSize) - 1);
  const index = Math.min(page, lastPage);
  const priced = rows.filter((r) => r.values.return_1 != null);
  const gain = priced.filter((r) => (r.values.return_1 ?? 0) > 0).length;
  const flat = priced.filter((r) => r.values.return_1 === 0).length;
  const coverage = fields.reduce((n, f) => n + f.count, 0);
  const width = rows.length * fields.length;
  const recent = timeline.slice(-40);
  const peak = Math.max(1, ...recent.map((item) => item.count));

  return (
    <section className="desk-study daily-matrix" aria-label="日频研究截面" aria-busy={loading}>
      <header className="ds-heading">
        <div>
          <h3>日频研究截面</h3>
          <small>
            当日发现候选池 ·{' '}
            {loading
              ? '正在切换日期…'
              : '归档可用时间 ' + (data.availableAt?.slice(0, 16).replace('T', ' ') ?? '—')}
          </small>
        </div>
        <div className="ds-controls">
          {onMarket && (
            <label>
              市场
              <select
                value={market}
                onChange={(e) => {
                  onMarket(e.target.value);
                  paginate(0);
                }}
              >
                <option value="ALL">沪深 A 股</option>
                <option value="SH">沪市</option>
                <option value="SZ">深市</option>
              </select>
            </label>
          )}
          {openResearch && data.day && (
            <button disabled={loading} onClick={() => openResearch(data.day!)}>
              研究截至当日的股票池 ↗
            </button>
          )}
          <label>
            样本日期
            <select value={day || data.day || ''} onChange={(e) => changeDay(e.target.value)}>
              {[...timeline].reverse().map((x) => (
                <option key={x.day}>{x.day}</option>
              ))}
            </select>
          </label>
        </div>
      </header>
      <div className="dm-top">
        <Panel title="当日截面">
          <dl className="dm-kpis">
            <div>
              <dt>收录股票</dt>
              <dd>
                {rows.length}
                <small> 只</small>
              </dd>
            </div>
            <div>
              <dt>上涨占比</dt>
              <dd>{priced.length ? ((100 * gain) / priced.length).toFixed(1) + '%' : '—'}</dd>
            </div>
            <div>
              <dt>特征覆盖率</dt>
              <dd>{width ? ((100 * coverage) / width).toFixed(1) + '%' : '—'}</dd>
            </div>
          </dl>
          <p className="ds-note">
            上涨 {gain} · 持平 {flat} · 下跌 {priced.length - gain - flat} · 缺少日涨跌{' '}
            {rows.length - priced.length}
          </p>
        </Panel>
        <Panel title="沪深历次归档股票数" aside={<small>最近 {recent.length} 期</small>}>
          <div className="dm-timeline">
            {recent.map((x) => (
              <button
                type="button"
                key={x.day}
                aria-label={x.day + '，' + x.count + ' 只'}
                title={x.day + ' · ' + x.count + ' 只'}
                aria-pressed={data.day === x.day}
                onClick={() => changeDay(x.day)}
              >
                <i style={{ height: (100 * x.count) / peak + '%' }} />
              </button>
            ))}
          </div>
          <div className="dm-range">
            <small>{recent[0].day}</small>
            <small>{recent[recent.length - 1].day}</small>
          </div>
        </Panel>
      </div>
      <Panel
        title="股票特征矩阵"
        aside={
          <input
            type="search"
            aria-label="筛选股票或行业"
            placeholder="搜索股票或行业"
            value={search}
            onChange={(e) => {
              find(e.target.value);
              paginate(0);
            }}
          />
        }
      >
        <div className="dm-scroll">
          <table>
            <thead>
              <tr>
                <th scope="col">股票 / 当期行业或主题</th>
                <th scope="col">价格（元）</th>
                {fields.map((f) => (
                  <th
                    key={f.key}
                    scope="col"
                    aria-sort={sort === f.key ? (desc ? 'descending' : 'ascending') : 'none'}
                  >
                    <button
                      type="button"
                      onClick={() => {
                        descending(sort === f.key ? !desc : true);
                        setSort(f.key);
                        paginate(0);
                      }}
                    >
                      {f.label} {sort === f.key ? (desc ? '↓' : '↑') : ''}
                    </button>
                    <small>覆盖 {f.count} 只</small>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {filtered.slice(index * pageSize, (index + 1) * pageSize).map((r) => (
                <tr key={r.code}>
                  <th scope="row">
                    <button type="button" title="查看个股行情" onClick={() => openStock(r.code)}>
                      {r.name || '名称缺失'} ↗
                    </button>
                    <small title={r.sectors.join('、')}>{r.sectors.join('、') || '行业未收录'}</small>
                  </th>
                  <td>{r.price?.toFixed(2) ?? '—'}</td>
                  {fields.map((f) => (
                    <td key={f.key} className={tone(r.values[f.key], f.key)}>
                      {display(r.values[f.key], f.unit)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {!filtered.length && <p className="ds-note">当前筛选没有匹配的股票。</p>}
        <footer className="dm-footer">
          <small>
            {filtered.length} 只股票 · 波动按日收益均方根计算 · 成交额比为当日与此前 20 日均额之比
          </small>
          <span>
            <button aria-label="上一页" disabled={index === 0} onClick={() => paginate(index - 1)}>
              ‹
            </button>{' '}
            {index + 1} / {lastPage + 1}{' '}
            <button aria-label="下一页" disabled={index === lastPage} onClick={() => paginate(index + 1)}>
              ›
            </button>
          </span>
        </footer>
      </Panel>
    </section>
  );
}
