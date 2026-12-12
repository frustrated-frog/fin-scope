import { useState } from 'react';
import type { ExitHorizon, OvernightAutomationJob, OvernightMode, OvernightQuantEvaluation } from './overnightTypes';
import { horizonLabels, percent } from './OvernightHorizons';

const probability = (n?: number | null) => n == null ? '样本不足' : `${(100 * n).toFixed(1)}%`;
const family = { DAILY_MINUTE: '日线＋分钟', JOINT: '联合模型', LOCAL: '个股模型' };
const methods = { base: '原榜', selected: '净收益排序', risk: '涨跌风险对照', riskBase: '风险组同期原榜' };

export function ShadowRanking({ job, onSelect }: { job: OvernightAutomationJob; onSelect: (code: string) => void }) {
  const [target, setTarget] = useState<ExitHorizon>('10:00');
  const [risk, setRisk] = useState(false);
  const study = job.shadowStudy;
  const result = study?.targets[target];
  if (!study || !result) {
    return <p>该窗口没有冻结 V2 估计。</p>;
  }
  const rows = result.rows ?? [];
  const available = rows[0]?.riskScore != null;
  const selected = available && risk ? [...rows].sort((a, b) => (b.riskScore ?? 0) - (a.riskScore ?? 0) || a.code.localeCompare(b.code)) : rows;
  const direction = new Map(study.direction?.rows?.map(r => [r.code, r]));
  return <section className="overnight-factor-panel" aria-label="V2 排序研究">
    <header><b>{available && risk ? '涨跌风险对照' : '净收益排序'} · 原扫描 {study.count} 只</b>
      <span>{study.computedAt.slice(11, 19)} {study.origin === 'LATE' ? '超时，仅供回看' : '冻结'} · 往返 {study.costBps} bp · 验证中</span></header>
    <p>按次日扣费收益的相对名次训练。预估收益由独立回归模型计算，最高排名也可能亏损。方向校准以次日收盘相对决策价计算。</p>
    <div className="overnight-window-filter" role="group" aria-label="V2 退出时点">
      {(Object.keys(horizonLabels) as ExitHorizon[]).map(t => <button key={t} type="button" aria-pressed={target === t && !(risk && available)}
        onClick={() => { setTarget(t); setRisk(false); }}>{horizonLabels[t]}</button>)}
      {available && <button type="button" aria-pressed={risk} onClick={() => setRisk(true)}>10:00 涨跌风险对照</button>}
      <span>训练 {result.days} 日 / {result.samples} 条 · 结算截至 {result.through?.replace('T', ' ').slice(0, 16) ?? '暂无'}</span>
    </div>
    {available && risk && <p>按收盘上涨概率和次日 10 点低下行风险的分位数等权排序。缺项按中性分位计。此规则在查看首轮回放后提出。</p>}
    {selected.length ? <table><thead><tr><th>排名 / 股票</th><th>预估扣费收益</th><th>亏损 ≥ 2% 概率</th>
      <th>收盘上涨概率 · 原值 → 校准</th>{result.preferred && <th>{family[result.preferred]}参考</th>}</tr></thead>
      <tbody>{selected.map((r, i) => {
        const d = direction.get(r.code);
        return <tr key={r.reportId}><th><button type="button" onClick={() => onSelect(r.code)}>{i + 1}　{job.candidates?.find(c => c.instrumentCode === r.code)?.instrumentName ?? r.code}</button>
          <small>{r.code}</small></th><td data-change={Math.sign(r.expected)}>{percent(r.expected)}</td>
          <td>{probability(r.lossProbability)}</td><td>{d ? `${probability(d.original)} → ${probability(d.calibrated)}` : '校准样本不足'}</td>
          {result.preferred && <td>{r.referenceEstimate == null ? '无估计' : percent(r.referenceEstimate)}</td>}</tr>;
      })}</tbody></table> : <p>有效样本不足或收益无区分度。至少需要 {result.minimumDays} 个训练日，每日至少 6 个结算样本，当前至少 3 只。</p>}
    {result.preferred && <p>参考模型按 {result.pairedDays} 个同窗配对日的平均绝对误差和前三收益选取。</p>}
  </section>;
}

export function ShadowPerformance({ data, mode }: { data: OvernightQuantEvaluation; mode: OvernightMode }) {
  const study = data.shadow;
  const tail = mode === 'TAIL_ENTRY';
  const [origin, setOrigin] = useState<'forward' | 'replay'>();
  const [k, setK] = useState(3);
  const [cutoff, setCutoff] = useState('14:30');
  const [capital, setCapital] = useState(10000);
  if (!study) {
    return data.shadowError ? <p role="alert">V2 统计读取失败，保留原研究结果。</p> : null;
  }
  const selected = study[origin ?? (study.forward.start ? 'forward' : 'replay')] ?? study.forward;
  const window = tail ? cutoff : '15:00';
  const d = selected.directions.find(row => row.cutoff === window);
  const groups = selected.groups.filter(g => g.k === k && g.cutoff === window);
  const maxSpread = Math.max(.0001, ...groups.map(g =>
    g.shadow != null && g.original != null ? Math.abs(g.shadow - g.original) : 0));
  const order = ['base', 'selected', 'riskBase', 'risk'];
  const accounts = selected.accounts.filter(a => a.cutoff === window && a.capital === capital)
    .sort((a, b) => order.indexOf(a.method) - order.indexOf(b.method));
  return <section className="overnight-factor-panel overnight-shadow" aria-label="V2 预测检验">
    <header><b>V2 预测检验 · {selected.origin === 'FORWARD' ? '前向冻结' : '历史回放'}</b>
      <span>{selected.start ? `${selected.start} — ${selected.end}` : '等待首个窗口'} · 统计截至 {selected.through.slice(0, 16).replace('T', ' ')}</span></header>
    <div className="overnight-window-filter" role="group" aria-label="检验来源和决策时间">
      <button type="button" aria-pressed={selected.origin === 'FORWARD'} onClick={() => setOrigin('forward')}>前向冻结</button>
      {study.replay && <button type="button" aria-pressed={selected.origin === 'REPLAY'} onClick={() => setOrigin('replay')}>历史回放</button>}
      {tail && ['14:30', '14:45'].map(t => <button type="button" key={t} aria-pressed={cutoff === t} onClick={() => setCutoff(t)}>{t}</button>)}
      <span>{selected.origin === 'REPLAY' ? '按当时可得数据重新计算，风险对照为看过样本后追加的实验。' : '仅统计按时冻结的 V2 结果。'}</span>
    </div>
    {d ? <><div className="on-quality" aria-label="次日收盘方向">
      <div><small>次日收盘方向 · {window}</small><b>{d.days} 日 / {d.count} 条</b></div>
      <div><small>实际上涨率</small><b>{probability(d.actualUp)}</b></div>
      <div><small>方向命中率 · 原值 → 校准</small>
        <b>{probability(d.originalHit)} <i>→</i> <em>{probability(d.shadowHit)}</em></b></div>
      <div><small>Brier 误差 · 原值 → 校准</small>
        <b>{d.original.toFixed(4)} <i>→</i> <em>{d.shadow.toFixed(4)}</em></b></div>
    </div>
      <p>每个交易日等权，按 50% 划分涨与不涨。Brier 衡量概率误差，越低越好。</p></> : <p>该时点暂无已结算的方向配对。</p>}
    {tail && <><div className="overnight-window-filter" role="group" aria-label="排名范围">
      {[1, 3, 5].map(n => <button type="button" key={n} aria-pressed={k === n} onClick={() => setK(n)}>前 {n} 名</button>)}
      <span>同一批候选 · 日均等权 · 未完整结算的组合不补位</span></div>
      {groups.length ? <table><thead><tr><th>次日退出 / 方法</th><th>配对 / 窗口</th><th>原榜扣费</th><th>实验扣费</th><th>差额 / 百分点</th><th>盈利比例 · 原 → 新</th></tr></thead>
        <tbody>{groups.map(g => {
          const delta = g.shadow != null && g.original != null ? (g.shadow - g.original) * 100 : null;
          return <tr key={g.target + g.method}><th>{horizonLabels[g.target]} · {methods[g.method]}</th><td>{g.paired} / {g.windows}</td>
            <td data-change={Math.sign(g.original ?? 0)}>{percent(g.original)}</td><td data-change={Math.sign(g.shadow ?? 0)}>{percent(g.shadow)}</td>
            <td data-change={Math.sign(delta ?? 0)} className="on-delta">
              {delta != null && <span aria-hidden="true"><i style={{ width: Math.abs(delta) / maxSpread / 2 + '%' }} /></span>}
              {delta == null ? '待结算' : `${delta > 0 ? '+' : ''}${delta.toFixed(2)}`}</td>
            <td>{g.paired ? `${probability(g.originalWinRate)} → ${probability(g.winRate)}` : '待结算'}</td></tr>;
        })}</tbody></table> : <p>暂无符合该排名范围的窗口。</p>}
      <p>原榜按共同候选的分时预计收益排序。上表用决策后 5 分钟的开盘价代理入场，按档案费率扣费。</p>
      {k === 3 && selected.accounts.some(a => a.cutoff === window) && <><div className="overnight-window-filter" role="group" aria-label="模拟本金">
        <b>前三整手模拟 · 次日 10:00 退出</b>{[10000, 100000].map(v => <button type="button" key={v} aria-pressed={capital === v} onClick={() => setCapital(v)}>{v / 10000} 万元</button>)}
        {accounts.length > 0 && <span>估值截至 {accounts[0].end} · 含滑点、佣金和印花税</span>}</div>
        {accounts.length > 0 ? <table><thead><tr><th>独立账户</th><th>窗口数</th><th>累计收益</th><th>最大回撤</th><th>费用 / 元</th><th>成交 / 未成交</th><th>余仓 / 告警</th></tr></thead>
          <tbody>{accounts.map(a => <tr key={a.method}><th>{methods[a.method]}</th><td>{a.windows}</td><td data-change={Math.sign(a.return)}>{percent(a.return)}</td>
            <td>{percent(a.drawdown)}</td><td>{a.fees.toFixed(2)}</td><td>{a.fills} / {a.unfilled}</td><td>{a.remaining} / {a.warnings}</td></tr>)}</tbody></table> : <p>所选本金暂无账户记录。</p>}
        <p>每只分配可用资金的三分之一，受整手和五分钟成交量限制。未卖出则跨日持有，除权、权益未知或沿用估值会记录告警。</p></>}
    </>}
  </section>;
}
