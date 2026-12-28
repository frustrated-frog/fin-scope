import { useState } from 'react';
import { ForwardInputs } from './ForwardInputs';
import {
  money, pct, ratio, signed, tone, type CashStarts, type EarningsCheck, type EarningsInterval,
  type ForwardReview, type ForwardStatus, type Ready,
} from './longHorizonReport';

const names: Record<string, string> = { EP_ONLY: 'L1 加盈价比', L4: 'L4 盈价与盈利能力' };
const variants: Record<string, string> = {
  L1: '0% · 只用 L1', W25: '25%', EP_ONLY: '50% · 已登记', W75: '75%', VALUE: '100% · 只用盈价比',
  LOW: '缺失取最低分', HIGH: '缺失取最高分', ALIGNED: '当月估值', LAG: '上月估值',
};
const target = '512890';
const candidates = Object.keys(names);
const local = (value: string) => value.slice(0, 16).replace('T', ' ');
const cases = ['base', 'friction', 'delay'];

function validForward(data: ForwardStatus) {
  const { rules, upcoming, latest, captured, missed } = data;
  if (!data.digest || !data.registered || !Number.isInteger(captured) || captured < 0 || !Array.isArray(missed) ||
      rules?.primary !== 'EP_ONLY' || rules.secondary !== 'L4' || rules.target !== target || rules.minMonths !== 18 ||
      !rules.start || (upcoming && !(Date.parse(upcoming.cutoff) > Date.parse(upcoming.start)))) {
    return false;
  }
  if (!latest) {
    return true;
  }
  const clean = latest.mode === 'SCORES_VERIFIED';
  return (clean || latest.mode === 'REPLAY_ONLY') && latest.months > 0 && latest.start > rules.start.slice(0, 10) &&
    latest.through >= latest.start && latest.months === latest.checks?.length &&
    clean === latest.checks.every(row => row.state === 'MATCH') && (!clean || captured >= latest.months) &&
    (!latest.firstReview || (clean && !latest.pending && latest.months >= rules.minMonths)) &&
    Number.isFinite(latest.references?.[target]) && candidates.every(key => cases.every(id => {
      const point = latest.accounts?.[key]?.[id];
      return Number.isFinite(point?.net) && Number.isFinite(point?.drawdown);
    }));
}

function validChecks(data: EarningsCheck, starts: CashStarts) {
  return data.baseline === starts.digest && data.target === target && (['full', 'holdout'] as const).every(id => {
    const span = data.intervals?.[id];
    const source = starts.launches.find(a => a.kind === id);
    return span && source && source.signal === span.signal && source.start === span.start && source.end === span.end &&
      span.fund === source.references[target] && Number.isFinite(span.pairedFund) &&
      span.start <= span.pairedStart && span.pairedStart <= span.end &&
      Object.keys(variants).every(key => {
        const item = span.rows?.[key];
        return item && [item.net, item.drawdown, item.costRate, item.missingSelections, item.pending, item.withoutLeaders]
          .every(Number.isFinite);
      }) && Math.abs(span.rows.EP_ONLY.net - source.accounts.EP_ONLY.base.net) < .000001 &&
      span.rows.ALIGNED.months === span.rows.LAG.months;
  });
}

type Accounts = Pick<ForwardReview, 'accounts' | 'references'>;

function Outcomes({ data, open }: { data: Accounts; open?: (key: string) => void }) {
  return <table aria-label={open ? '候选历史对照' : '登记后回放'}>
    <thead><tr><th>规则</th><th>净收益</th><th>回撤</th><th>双倍摩擦</th><th>晚一日</th><th>差 / 百分点</th></tr></thead>
    <tbody>{candidates.map(key => {
      const { base, friction, delay } = data.accounts[key];
      const gap = base.net - data.references[target];
      return <tr key={key}>
        <th scope="row">{open ? <button type="button" onClick={() => open(key)}>{names[key]} →</button> : names[key]}</th>
        {[base.net, base.drawdown, friction.net, delay.net].map((v, i) => <td key={i} className={tone(v)}>{pct(v)}</td>)}
        <td className={tone(gap)}>{signed(gap)}</td>
      </tr>;
    })}</tbody>
  </table>;
}

function Recent({ latest }: { latest: ForwardReview }) {
  const missed = latest.checks.filter(row => row.state !== 'MATCH');
  return <section className="lh-panel">
    <header><h4>{missed.length ? '仅历史回放' : '事前评分已核验 · 成交为模拟'}</h4>
      <span>{latest.start} 至 {latest.through} · 红利低波 {pct(latest.references[target])}</span></header>
    {missed.length > 0 && <p className="lh-warn">跨月账户不能计入前向结果。{missed.map(r =>
      r.day + (r.state === 'MISSING' ? ' 漏记' : ' 输入变化')).join('，')}</p>}
    <Outcomes data={latest} />
    {latest.pending && <p className="lh-warn">账本有待核事项，暂停统计复核。</p>}
    {latest.firstReview && candidates.map(key => {
      const item = latest.firstReview?.[key];
      return <p key={key}>首 18 月 · {names[key]}　{item?.mean != null && item.lower != null && item.upper != null &&
        item.adjusted != null ? <>月均差 {signed(item.mean)} 个百分点，95% 区间 [{signed(item.lower)}，{signed(item.upper)}]，
        Holm 校正 p = {item.adjusted.toFixed(4)}</> : '缺少可用差异，无法检验。'}</p>;
    })}
  </section>;
}

export function ForwardEvidence({ data }: { data: ForwardStatus }) {
  if (!validForward(data)) {
    return <p role="alert">前向留样与复核结果不一致，暂停展示。</p>;
  }
  const { rules, upcoming, latest } = data;
  const usable = latest?.mode === 'SCORES_VERIFIED' ? latest.months : 0;
  return <>
    <section className="lh-panel lh-forward">
      <header><h4>独立前向验证 · 只登记研究</h4>
        <span title={data.digest}>登记于 {local(data.registered)} · 上海时间　<code>{data.digest.slice(0, 12)}</code></span></header>
      <dl className="lh-kpis">
        <div><dt>已留样 / 次</dt><dd>{data.captured}</dd></div>
        <div><dt>漏记 / 次</dt><dd>{data.missed.length}</dd></div>
        <div><dt>连续核验 / 完整月</dt><dd>{usable} / {rules.minMonths}</dd></div>
        <div><dt>最近结算</dt><dd>{latest?.through ?? '尚无完整月'}</dd></div>
      </dl>
      {upcoming ? <p>留样窗口　<strong>{local(upcoming.start)} 至 {local(upcoming.cutoff)} 前</strong>　上海时间 · 手动采集</p>
        : <p>等待下一年度交易日历核验。</p>}
      {data.missed.length > 0 && <p className="lh-warn">缺少事前记录　{data.missed.join('，')}</p>}
      <p>冻结后由现金起步。主候选为 L1 加盈价比，次候选为 L4，主要对照为 512890。漏记或事后修改输入，累计结果只作回放。首 18 个完整月统一检验，不启动账户。</p>
    </section>
    {latest && <Recent latest={latest} />}
    <ForwardInputs data={data} />
  </>;
}

function Earnings({ interval }: { interval: EarningsInterval }) {
  const base = interval.rows.EP_ONLY;
  return <section className="lh-panel lh-variation">
    <header><h4>简化规则 · 改一项再比较</h4><span>其余权重归 L1</span></header>
    <table aria-label="盈价比权重与缺失敏感性">
      <thead><tr><th>盈价比权重或假设</th><th>收益</th><th>回撤</th><th>差 / 百分点</th><th>缺值入选</th><th>待核计数</th></tr></thead>
      <tbody>{Object.entries(variants).map(([id, title]) => {
        const r = interval.rows[id];
        const diff = r.net - (id === 'ALIGNED' || id === 'LAG' ? interval.pairedFund : interval.fund);
        return <tr key={id} data-baseline={id === 'EP_ONLY'} data-group={id === 'LOW' || id === 'ALIGNED'}>
          <th scope="row">{title}</th><td className={tone(r.net)}>{pct(r.net)}</td>
          <td className={tone(r.drawdown)}>{pct(r.drawdown)}</td><td className={tone(diff)}>{signed(diff)}</td>
          <td>{r.missingSelections} 次</td><td className={r.pending ? 'lh-warn' : ''}>{r.pending}</td>
        </tr>;
      })}</tbody>
    </table>
    <p>差值均相对 512890。末两行同从 {interval.pairedStart} 起步，基金同期 {pct(interval.pairedFund)}。缺值入选按当月市盈率无效的股票累计次数计，极端分数不构成收益边界。</p>
    <p>主候选成本占本金 {ratio(base.costRate)}，静态扣除前三只正贡献后的收益为 <strong className={tone(base.withoutLeaders)}>{pct(base.withoutLeaders)}</strong>。资金未重新分配。除息参考差异 {base.basisGaps} 次。</p>
    <p>待核计数包含未解释的公司行为、减记、长期缺价的持仓日和期末缺价。同一证券可能重复计数。</p>
  </section>;
}

type Props = {
  report: Pick<Ready, 'forward' | 'forwardError' | 'cashStarts' | 'earningsCheck' | 'earningsError'>;
  initialKind?: 'full' | 'holdout';
  open: (key: string, kind: 'full' | 'holdout') => void;
};

export function CandidateValidation({ report, initialKind = 'full', open }: Props) {
  const [id, choose] = useState(initialKind);
  const { cashStarts: starts, earningsCheck: checks, forward, earningsError, forwardError } = report;
  const source = starts?.launches.find(row => row.kind === id);
  if (!starts || !source) {
    return <p role="status">缺少独立起步的多起点研究，暂时无法比较候选。</p>;
  }
  const primary = starts.summary.EP_ONLY.base;
  const friction = source.accounts.EP_ONLY.friction.net - source.references[target];
  return <>
    <section className="lh-level">
      <div className="lh-picker">
        <h4>历史拆分 · 从现金重新起步</h4>
        <nav aria-label="候选核验起点">{(['full', 'holdout'] as const).map(key =>
          <button type="button" key={key} aria-pressed={id === key} onClick={() => choose(key)}>
            {key === 'full' ? '全期' : '留出起点'}</button>)}</nav>
        <span>{source.start} 至 {source.end} 收盘 · {source.days} 个交易日 · {money(starts.cases.base.capital)} 元</span>
      </div>
      <div className="lh-line">
        <span>沪深 300 <b className={tone(source.references['000300'])}>{pct(source.references['000300'])}</b></span>
        <span>510300 <b className={tone(source.references['510300'])}>{pct(source.references['510300'])}</b></span>
        <span>510880 上证红利 <b className={tone(source.references['510880'])}>{pct(source.references['510880'])}</b></span>
        <span>主要参照　512890 红利低波 <b className={tone(source.references[target])}>{pct(source.references[target])}</b></span>
      </div>
    </section>
    <div className="lh-pair lh-validation">
      <div className="lh-stack">
        <section className="lh-panel">
          <header><h4>两条候选 · 公告校准后</h4><span>差值相对 512890</span></header>
          <Outcomes data={source} open={key => open(key, id)} />
          <p><strong>L1 加盈价比</strong>　低下行与少跳涨占一半，滚动市盈率倒数占一半。L4 把后一半均分给盈价比和盈利能力。简化规则来自看过历史留出后的拆分。</p>
          <p>简化规则的佣金和滑点翻倍后，相对基金 <strong className={tone(friction)}>{signed(friction)}</strong> 个百分点。全期 {primary.count} 个重叠年度窗口中，亏损 {primary.losses} 个，领先基金 {primary.wins[target]} 个。</p>
          {candidates.some(k => cases.some(c => source.accounts[k][c].pending > 0)) &&
            <p className="lh-warn">所选历史区间有待核记录，需结合原账本判断。</p>}
        </section>
        {forwardError ? <p role="alert">{forwardError}</p> : forward ? <ForwardEvidence data={forward} /> :
          <p role="status">未找到独立前向登记，历史复验不计为前向样本。</p>}
      </div>
      {earningsError ? <p role="alert">{earningsError}</p> : !checks ? <p role="status">该截点暂无估值敏感性复验。</p> :
        validChecks(checks, starts) ? <Earnings interval={checks.intervals[id]} /> :
        <p role="alert">估值诊断与多起点账本不符，暂停展示。</p>}
    </div>
  </>;
}
