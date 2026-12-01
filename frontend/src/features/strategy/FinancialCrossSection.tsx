import { useMemo, useState } from 'react';
import { KPIs, Panel } from './DeskStudy';

type Metric = 'cap' | 'pe' | 'pb' | 'roe' | 'revenue';
interface Stock {
  code: string;
  name: string | null;
  industry: string | null;
  values: Record<Metric, number | null>;
  momentum: number | null;
  technicalDay: string | null;
  period: string | null;
  notice: string | null;
  revision: string | null;
}
export interface CrossSection {
  day: string | null;
  sourceDay: string | null;
  fields: { key: Metric; label: string; count: number }[];
  rows: Stock[];
}
type SortKey = Metric | 'momentum';
function value(row: Stock, key: SortKey) {
  return key === 'momentum' ? row.momentum : row.values[key];
}
function display(key: SortKey, n: number | null) {
  if (n == null) {
    return '—';
  }
  if (key === 'cap') {
    return (n / 1e8).toLocaleString('zh-CN', { maximumFractionDigits: 2, minimumFractionDigits: 2 });
  }
  if (key === 'roe' || key === 'revenue' || key === 'momentum') {
    return (100 * n).toFixed(2) + '%';
  }
  return n.toFixed(2);
}
export function FinancialCrossSection({ data }: { data: CrossSection }) {
  const [search, setSearch] = useState('');
  const [key, sort] = useState<SortKey>('cap');
  const [desc, descending] = useState(true);
  const [page, turn] = useState(0);
  const [selected, choose] = useState<Stock>();
  const rows = useMemo(() => {
    const needle = search.trim().toLowerCase();
    return data.rows
      .filter((r) => [r.name, r.industry, r.code].some((s) => s?.toLowerCase().includes(needle)))
      .sort((a, b) => {
        const left = value(a, key),
          right = value(b, key);
        if (left == null || right == null) {
          return Number(left == null) - Number(right == null);
        }
        return (desc ? right - left : left - right) || a.code.localeCompare(b.code);
      });
  }, [data, search, key, desc]);
  const columns: { key: SortKey; label: string }[] = [
    ...data.fields.map((f) => ({ key: f.key, label: f.key === 'cap' ? '总市值（亿元）' : f.label })),
    { key: 'momentum', label: '20 日动量' },
  ];
  const size = 15,
    pages = Math.max(1, Math.ceil(rows.length / size));
  return (
    <>
      <KPIs
        items={data.fields.map((f) => [
          f.label + '覆盖',
          f.count.toLocaleString() + ' / ' + data.rows.length.toLocaleString(),
        ])}
      />
      <Panel
        title="历史股票截面"
        aside={
          <small>
            估值日 {data.day ?? '—'} · 成分日 {data.sourceDay ?? '—'}
          </small>
        }
      >
        <div className="fr-table-tools">
          <input
            aria-label="筛选截面股票"
            placeholder="搜索股票名称或行业"
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              turn(0);
              choose(undefined);
            }}
          />
          <small>{rows.length.toLocaleString()} 只股票 · 点击列名排序</small>
        </div>
        <div className="ds-scroll">
          <table>
            <thead>
              <tr>
                <th>股票名称</th>
                <th>历史行业</th>
                {columns.map((c) => (
                  <th key={c.key} aria-sort={key === c.key ? (desc ? 'descending' : 'ascending') : 'none'}>
                    <button
                      onClick={() => {
                        descending(key === c.key ? !desc : true);
                        sort(c.key);
                        turn(0);
                      }}
                    >
                      {c.label}
                      {key === c.key ? (desc ? ' ↓' : ' ↑') : ''}
                    </button>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.slice(page * size, (page + 1) * size).map((r) => (
                <tr key={r.code}>
                  <td>
                    <button aria-pressed={r === selected} onClick={() => choose(r)}>
                      {r.name ?? '名称缺失'} ↗
                    </button>
                  </td>
                  <td>{r.industry ?? '—'}</td>
                  {columns.map((c) => (
                    <td key={c.key}>{display(c.key, value(r, c.key))}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {rows.length === 0 && <p className="ds-note">当前条件没有匹配的股票。</p>}
        {selected && (
          <div className="fr-vintage">
            <strong>{selected.name}</strong>
            <span>财报期 {selected.period ?? '—'}</span>
            <span>公告日 {selected.notice ?? '—'}</span>
            <span>版本可用日 {selected.revision ?? '—'}</span>
            <span>技术指标日期 {selected.technicalDay ?? '—'}</span>
          </div>
        )}
        <footer className="fr-foot">
          <small>估值取当日收盘，财报按公开版本匹配。横线表示该字段缺少历史数据。</small>
          <span>
            <button disabled={!page} onClick={() => turn(page - 1)}>
              上一页
            </button>{' '}
            {page + 1} / {pages}{' '}
            <button disabled={page + 1 >= pages} onClick={() => turn(page + 1)}>
              下一页
            </button>
          </span>
        </footer>
      </Panel>
    </>
  );
}
