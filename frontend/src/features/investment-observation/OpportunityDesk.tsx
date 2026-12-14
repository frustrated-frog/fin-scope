import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import { type Lane, type Lead, type Opportunities, type Study, type StudyOptions, companies,
  contrary, laneNotes, lanes, matches, researchDraft, verification } from './opportunityModel';
import { dateTime, signed, subtypeLabels } from './reactionTypes';
import { tone } from './reactionBoardModel';
import { OpportunityHistory } from './OpportunityHistory';
import './OpportunityDesk.css';

const endpoint = '/api/investment-reactions/opportunities';
const defaultOptions: StudyOptions = { exit: 5, afternoon: false, isolated: false, costBp: 20 };
const perPage = 12;
type Actions = { onOpen: (id: number) => void; onResearch?: (question: string) => void };
type Props = Actions & { revision: number; onRevision: (revision: number) => void };

function amount(value?: number | null) {
  return value == null ? '—' : Math.abs(value) >= 1e8 ? signed(value / 1e8, ' 亿') : signed(value / 1e4, ' 万');
}

function responseLabel(row: Lead, asOf: string) {
  if (row.failed) {
    return '更新异常';
  }
  if (row.relativePp != null) {
    return signed(row.relativePp, ' pp');
  }
  return matches(row, 'waiting', asOf) ? '待首日收盘' : '行情待核';
}

function LeadEvidence({ row, asOf }: { row: Lead; asOf: string }) {
  const { accounts, flow, sector, scan } = row;
  const risks = contrary(row);
  const close = row.lastSession || row.firstSession;
  const behind = !row.failed && row.sessions < 5 && close && (sector?.date ?? '') > close;
  const clues = [
    matches(row, 'lag', asOf) && '行业近五日上涨并领先行业均值，个股披露前五日落后沪深300',
    matches(row, 'active', asOf) && '披露后相对走强并放量',
    !row.failed && (row.beforePp ?? 0) >= 5 && '公开前五日已领先至少 5 pp，核查是否提前反映',
    row.sector?.netInflow != null && row.sector.netInflow < 0 && (row.sector.return5d ?? 0) > 0 &&
      '行业近五日上涨，快照当日主力净流出',
    ...risks,
    row.backfill && '历史补录',
    row.failed && '更新失败，未采用旧行情',
    behind && '个股观察仍待更新，行业快照日期更晚',
    row.sameWindow > 1 && `所选范围内同股同首日有 ${row.sameWindow} 条记录`,
  ].filter(Boolean);
  return <>
    <div className="op-prices">
      <div>事前五日相对<b data-sign={tone(row.failed ? null : row.beforePp)}>{row.failed ? '—' : signed(row.beforePp, ' pp')}</b></div>
      <div>{row.sessions ? `截至 T+${row.sessions} 相对` : '披露后相对'}<b data-sign={tone(row.failed ? null : row.relativePp)}>{responseLabel(row, asOf)}</b></div>
      <div>成交量 / 事前均量<b>{row.failed || row.volumeRatio == null ? '—' : row.volumeRatio.toFixed(2) + ' 倍'}</b></div>
      <div>{row.lastSession ? '观察收盘日' : '首个观察日'}<b>{row.lastSession || row.firstSession || '待核验'}</b></div>
    </div>
    <dl className="op-evidence">
      <dt>行业</dt><dd>{sector ? <><b>{sector.name}</b> · 近五日 <span data-sign={tone(sector.return5d)}>{signed(sector.return5d, '%')}</span>
        {' '}· 相对行业均值 <span data-sign={tone(sector.excess5d)}>{signed(sector.excess5d, ' pp')}</span> · 主力 {amount(sector.netInflow)}
        <small>{sector.date} · 归属 {sector.membershipDate}</small></> : '近 30 日扫描未匹配近 7 日完整行业快照'}</dd>
      <dt>选股</dt><dd>{scan ? <>{scan.admitted ? '通过初筛' : '未入围'}
        {scan.rank != null && ` · 初评第 ${scan.rank} 名`}<small>{scan.date} · 最近覆盖批次</small></> : '近 30 日未见成功扫描记录'}</dd>
      <dt>资金</dt><dd>{flow?.netInflow != null ? <>个股主力净流入 <span data-sign={tone(flow.netInflow)}>{amount(flow.netInflow)}元</span>
        <small>{flow.date}</small></> : '近 7 日无完整个股日资金流'}</dd>
      <dt>财报</dt><dd>{accounts ? <>营收同比 {signed(accounts.revenueGrowth, '%')} · 归母同比 {signed(accounts.profitGrowth, '%')}
        {' '}· 经营现金流 / 净利 {accounts.cashConversion == null ? '—' : accounts.cashConversion.toFixed(1) + '%'}
        <small>{accounts.period} · {accounts.published} 披露</small></> : '本地缺少可用的合并报表指标'}</dd>
    </dl>
    <div className="op-check">
      {!!clues.length && <p className={risks.length ? 'op-warn' : ''}>{clues.join(' · ')}</p>}
      <p><b>下一步核实</b>　{verification(row)}</p>
    </div>
  </>;
}

function Dossier({ row, asOf, onOpen, onResearch, options, onChange }: Actions & {
  row: Lead; asOf: string; options: StudyOptions; onChange: (next: StudyOptions) => void;
}) {
  const [retry, setRetry] = useState(0);
  const [loaded, setLoaded] = useState<{ key: string; data?: Study; error?: string }>();
  const specific = row.subtype !== 'DIRECT_COMPANY_ACTION';
  const params = new URLSearchParams(Object.entries(options).map(([key, value]) => [key, String(value)]));
  const url = `${endpoint}/${row.id}/study?${params}`;
  const key = url + '#' + retry;
  const result = loaded?.key === key ? loaded : undefined;
  const { id, subtype } = row;
  const { exit, costBp, afternoon, isolated } = options;
  useEffect(() => {
    if (!specific) {
      return;
    }
    const abort = new AbortController();
    void api<Study>(url, { signal: abort.signal }).then(data => {
      if (data?.id !== id || data.subtype !== subtype || data.exit !== exit || data.costBp !== costBp
          || data.afternoon !== afternoon || data.isolated !== isolated || !Array.isArray(data.daily)) {
        throw new Error('对照样本或计算条件不一致');
      }
      if (!abort.signal.aborted) {
        setLoaded({ key, data });
      }
    }).catch(reason => {
      if (!abort.signal.aborted) {
        setLoaded({ key, error: reason instanceof Error ? reason.message : '无法读取历史对照' });
      }
    });
    return () => abort.abort();
  }, [id, subtype, key, url, specific, exit, costBp, afternoon, isolated]);

  return <>
    <section className="op-panel op-dossier" aria-label="公司证据">
      <header>
        <h4>{row.name || row.code} <small>{row.code}　{sampleLabel(row)}</small></h4>
        <button onClick={() => onOpen(row.id)}>原文与跟踪 ↗</button>
        {onResearch && <button className="op-primary" onClick={() => onResearch(researchDraft(row, asOf, result?.data))}>带入研究 →</button>}
      </header>
      <h5>{row.title}</h5>
      <div className="op-clock">公开 {dateTime(row.publishedAt)}　捕获 {row.capturedAt ? dateTime(row.capturedAt).slice(5) : '未记录'}　登记 {dateTime(row.registeredAt).slice(5)}</div>
      <LeadEvidence row={row} asOf={asOf} />
    </section>
    {specific ? <OpportunityHistory options={options} onChange={onChange} value={result?.data} error={result?.error || ''}
      onRetry={() => setRetry(value => value + 1)} onOpen={onOpen} />
      : <p className="op-panel op-empty">公司动态包含不同性质的事项，缺少统一子类，暂不汇总历史收益。</p>}
  </>;
}

function sampleLabel(row: Lead) {
  return subtypeLabels[row.subtype] || '未分类';
}

export function OpportunityDesk({ revision, onRevision, onOpen, onResearch }: Props) {
  const [period, setPeriod] = useState(7);
  const [lane, setLane] = useState<Lane>('all');
  const [query, setQuery] = useState('');
  const [type, setType] = useState('');
  const [sort, setSort] = useState('evidence');
  const [selection, select] = useState<number>();
  const [page, setPage] = useState(1);
  const [options, setOptions] = useState(defaultOptions);
  const [retry, setRetry] = useState(0);
  const [loaded, setLoaded] = useState<{ key: string; data?: Opportunities; error?: string }>();
  const key = [period, revision, retry].join(':');
  const result = loaded?.key === key ? loaded : undefined;
  const board = result?.data;
  useEffect(() => {
    const abort = new AbortController();
    void api<Opportunities>(endpoint + '?days=' + period, { signal: abort.signal }).then(data => {
      if (!Array.isArray(data?.leads) || !data.asOf || !Number.isSafeInteger(data.revision)) {
        throw new Error('机会列表格式异常，请重新读取');
      }
      if (!abort.signal.aborted) {
        setLoaded({ key, data });
        onRevision(data.revision);
      }
    }).catch(reason => {
      if (!abort.signal.aborted) {
        setLoaded({ key, error: reason instanceof Error ? reason.message : '读取失败' });
      }
    });
    return () => abort.abort();
  }, [key, period, onRevision]);

  const asOf = board?.asOf || '';
  const needle = query.trim().toLowerCase();
  const rows = (board?.leads ?? []).filter(row => (!type || row.subtype.startsWith(type)) &&
    [row.name, row.title, row.code, row.sector?.name, sampleLabel(row)].some(value => value?.toLowerCase().includes(needle)));
  const filtered = rows.filter(row => matches(row, lane, asOf));
  const groups = companies(filtered, sort);
  const pages = Math.max(1, Math.ceil(groups.length / perPage));
  const current = Math.min(page, pages);
  const visible = groups.slice((current - 1) * perPage, current * perPage);
  const selected = visible.find(group => group.some(row => row.id === selection)) || visible[0];
  const lead = selected?.find(row => row.id === selection) || selected?.[0];

  function reset() {
    setPage(1);
    select(undefined);
  }
  return <div className="io-desk op-desk">
    <div className="op-controls op-search">
      <select value={period} aria-label="披露范围" onChange={event => { setPeriod(Number(event.target.value)); reset(); }}>
        {[3, 7, 14].map(n => <option key={n} value={n}>近 {n} 日披露</option>)}
      </select>
      <input type="search" value={query} aria-label="查找机会" placeholder="公司、代码、行业或关键词"
        onChange={event => { setQuery(event.target.value); reset(); }} />
      <select value={type} aria-label="事件范围" onChange={event => { setType(event.target.value); reset(); }}>
        <option value="">全部事项</option><option value="CONTRACT_">合同与订单</option>
        <option value="EARNINGS_">业绩披露</option><option value="REPURCHASE_">股份回购</option>
        <option value="DIRECT_">自选公司动态</option>
      </select>
      <select value={sort} title="默认按披露日倒序，同日专项优先，再按行业、财报、资金三类资料的覆盖数排序" aria-label="机会排序" onChange={event => { setSort(event.target.value); reset(); }}>
        <option value="evidence">同日多源优先</option>
        <option value="recent">最新披露优先</option>
        <option value="relative">披露后相对表现 ↓</option>
      </select>
      <small>{board && `${board.from} 至 ${dateTime(board.asOf)} · 个股对照沪深300`}</small>
      <button onClick={() => setRetry(n => n + 1)}>重新读取</button>
    </div>
    {result?.error ? <p role="alert" className="op-warn">{result.error}，请重新读取。</p>
      : !board ? <p role="status" className="op-empty">正在核对近期披露和公司资料…</p> : <>
        <div className="op-lanes" role="group" aria-label="研究方向">
          {(Object.keys(lanes) as Lane[]).map(value => <button key={value} aria-pressed={value === lane}
            title={laneNotes[value]} onClick={() => { setLane(value); reset(); }}>
            {lanes[value]} <b>{new Set(rows.filter(row => matches(row, value, asOf)).map(row => row.code)).size}</b>
          </button>)}
        </div>
        <div className="op-note">{laneNotes[lane]} · {groups.length} 家 / {filtered.length} 条
          {board.truncated && <b className="op-warn"> · 仅覆盖最新 1,000 条，请缩短范围</b>}</div>
        {!lead || !selected ? <div className="op-empty op-panel">范围内暂无匹配公司　
          <button onClick={() => { setQuery(''); setType(''); setLane('all'); reset(); }}>清空筛选</button>
        </div> : <div className="op-layout">
          <section className="op-panel op-list" aria-label="候选公司">
            <div className="op-grid op-columns"><span>公司 / 代码</span><span>事项 / 行业</span><span>事前 5 日</span><span>披露后相对</span></div>
            {visible.map(group => {
              const row = group === selected ? lead : group[0];
              return <button key={row.code} className="op-grid op-row" aria-pressed={group === selected}
                onClick={() => select(row.id)} title={row.title}>
                <span><b>{row.watched && '★ '}{row.name || row.code}</b><small>{row.code}</small></span>
                <span><b>{sampleLabel(row)}{group.length > 1 && ' +' + (group.length - 1)}</b>
                  <small>{row.publishedAt.slice(5, 10)} · {row.sector?.name || '行业待核'}</small></span>
                <span data-sign={tone(row.failed ? null : row.beforePp)}>{row.failed ? '—' : signed(row.beforePp, ' pp')}</span>
                <span data-sign={tone(row.failed ? null : row.relativePp)}>{responseLabel(row, asOf)}
                  {!row.failed && row.sessions > 0 && <small>T+{row.sessions} · {row.lastSession?.slice(5)}</small>}</span>
              </button>;
            })}
            <footer><span>★ 自选 · pp 为百分点</span>
              <button disabled={current <= 1} onClick={() => setPage(current - 1)}>上一页</button>
              <small>{current} / {pages}</small><button disabled={current === pages} onClick={() => setPage(current + 1)}>下一页</button>
            </footer>
          </section>
          <div className="op-focus">
            {selected.length > 1 && <label className="op-more">同股 {selected.length} 条
              <select aria-label="切换同股事项" value={lead.id} onChange={event => select(Number(event.target.value))}>
                {selected.map(row => <option key={row.id} value={row.id}>{dateTime(row.publishedAt).slice(5)} · {row.title}</option>)}
              </select>
            </label>}
            <Dossier key={lead.id} row={lead} asOf={asOf} options={options} onChange={setOptions} onOpen={onOpen} onResearch={onResearch} />
          </div>
        </div>}
      </>}
  </div>;
}
