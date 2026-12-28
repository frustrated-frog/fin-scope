import type { OpeningStudy } from './OpeningEffects';
import type { Revision } from './RevisionEvidence';
import type { ReviewBasis } from './ReviewBasisEvidence';
import { DatedSignalEvidence, type SignalEvidence } from './DatedSignalEvidence';

type Block = { start: string; end: string; days: number; net: number; control: number; benchmark: number };
type Targets = Record<string, number>;
type FrozenPlan = SignalEvidence & {
  day: string; targetDay: string; version: number;
  weights?: Targets | null; control?: { version: number; weights: Targets };
};
export type Validation = {
  mechanism: 'inflow' | 'rotation' | 'reversal' | 'migration' | 'contracts';
  events?: number;
  eligible?: number;
  eventDays?: number;
  latest?: FrozenPlan;
  revision?: Revision;
  reviewBasis?: ReviewBasis;
  openingStudy?: OpeningStudy;
  complete?: number;
  screened?: number;
  blocks: Block[];
  forward: { days: number; windows: Block[]; reason?: string | null };
};

const explanation = {
  migration: '比较同一批股票的两个三日资金流窗口。历史数据为事后补取，行业相对强弱无法追踪同一笔资金的去向。',
  contracts: '按当时已采集的订单消息筛选。决策日涨跌可包含发布前的波动，合同金额不能直接视为利润。',
  inflow: '历史资金流为事后补取，输入覆盖决策日前三个连续交易日。具体使用天数见策略规则。模拟资金流独立留存。',
  rotation: '行业按当时可得的名单划分，以成交额扩张衡量交易活跃度，不能直接推断资金净流向。',
  reversal: '排除近期披露及已知营收、净利润负增长，仍可能遇到报表以外的突发利空。',
};

function change(value: number, spread = false) {
  return <span className={value > 0 ? 'positive' : value < 0 ? 'negative' : undefined}>
    {value > 0 && '+'}{(100 * value).toFixed(2)}{!spread && '%'}
  </span>;
}

function PlanComparison({ plan }: { plan: FrozenPlan }) {
  const { weights, control } = plan;
  const codes = [...new Set([...Object.keys(weights ?? {}), ...Object.keys(control?.weights ?? {})])].sort();
  const same = weights && control && codes.every(c => (weights[c] ?? 0) === (control.weights[c] ?? 0));
  return <>
    <div className="tr-line">
      <strong>主账户 #{plan.version}{control && ' 与对照 #' + control.version} 计划依据</strong>
      <span>{plan.day} 收盘决策 · {plan.targetDay} 开盘目标</span>
      {weights && control && <span>{same ? '目标权重相同' : '目标权重有差异'}</span>}
      <small>目标按账户净值计算，实际仓位以成交为准。</small>
    </div>
    {!weights ? <p>主账户缺少冻结权重。</p> : !control ? <p>等待决策日、开盘日和输入一致的对照计划。</p> :
      codes.length ? <div className="tr-scroll"><table aria-label="配对账户开盘目标">
        <thead><tr><th>证券</th><th>主账户 #{plan.version}</th><th>对照 #{control.version}</th><th>主账户减对照 / 百分点</th></tr></thead>
        <tbody>{codes.map(code => {
          const main = weights[code] ?? 0;
          const peer = control.weights[code] ?? 0;
          return <tr key={code}><th>{code}</th><td>{(100 * main).toFixed(2)}%</td>
            <td>{(100 * peer).toFixed(2)}%</td><td>{change(main - peer, true)}</td></tr>;
        })}</tbody>
      </table></div> : <p>两边均无目标持仓。</p>}
    <DatedSignalEvidence data={plan} live />
  </>;
}

export function StrategyValidation({ data, live }: { data: Validation; live: boolean }) {
  const rows = live ? data.forward.windows : data.blocks;
  const title = live ? '前向滚动验证' : '留出段分段复验';
  const ahead = rows.filter(r => r.net > r.control).length;
  const excess = rows.filter(r => r.net > r.benchmark).length;
  return <section aria-label={title}>
    <div className="tr-line">
      <strong>{title}</strong>
      {!!rows.length && <span>领先对照 {ahead}/{rows.length} 段 · 跑赢沪深 300 {excess}/{rows.length} 段</span>}
      <small>{live ? '开户后每 5 日更新一个 10 日窗口，窗口重叠，最近 12 段' :
        '连续持仓，每 10 个交易日分段，区间不重叠。历史样本已复用。'}</small>
    </div>
    {!live && <div className="tr-line">
      {data.screened != null && <span>全期资金流覆盖 {data.complete?.toLocaleString('zh-CN')} / {data.screened.toLocaleString('zh-CN')} 股日</span>}
      {data.events != null && <span>全期 {data.eventDays} 日识别到 {data.events} 个公司日，{data.eligible} 个进入价格筛查</span>}
      <span>{explanation[data.mechanism]}</span>
    </div>}
    {live && data.forward.reason && <div className="tr-line">{data.forward.reason} · 已记录 {data.forward.days} 个收盘日</div>}
    {live && data.latest && <PlanComparison plan={data.latest} />}
    {!!rows.length && <div className="tr-scroll"><table aria-label={title + '明细'}>
      <thead><tr><th>收盘区间</th><th>交易日</th><th>策略扣费</th><th>对照扣费</th><th>沪深 300</th>
        <th>较对照 / 百分点</th><th>较基准 / 百分点</th></tr></thead>
      <tbody>{rows.map(r => <tr key={r.start}>
        <th>{r.start} 至 {r.end}</th><td>{r.days}</td><td>{change(r.net)}</td><td>{change(r.control)}</td>
        <td>{change(r.benchmark)}</td><td>{change(r.net - r.control, true)}</td><td>{change(r.net - r.benchmark, true)}</td>
      </tr>)}</tbody>
    </table></div>}
  </section>;
}
