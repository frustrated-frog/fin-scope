import { RiskComparisonPanel } from './RiskComparisonPanel';
import { Panel, Table } from './DeskStudy';
import { fmt, methods, pct, signed, yuan, type Method, type Plan } from './portfolioPlanTypes';

type Props = { plan: Plan; name: (code: string) => string };
function Bar({ weight, prior }: { weight: number; prior?: number }) {
  return (
    <span className="pf-weight">
      <span className="pf-track" aria-hidden="true">
        <i style={{ width: Math.min(100, Math.max(0, weight * 100)) + '%' }} />
        {prior != null && <b style={{ left: Math.min(100, Math.max(0, prior * 100)) + '%' }} />}
      </span>
      {pct(weight)}
    </span>
  );
}
function Difference({ value }: { value: number }) {
  return (
    <span className="pf-difference" data-sign={Math.sign(value)}>
      {value > 0 ? '+' : ''}
      {pct(value)}
    </span>
  );
}
const palette = ['#68c7dc', '#81a4da', '#aa92c8', '#c9a379', '#629795', '#68778a'];
function PositionMix({ plan: p }: { plan: Plan }) {
  const sectors = [...p.sectors].sort((a, b) => Math.max(b.current, b.weight) - Math.max(a.current, a.weight));
  const groups = sectors.slice(0, 4).map((s, i) => ({ ...s, color: palette[i] }));
  if (sectors.length > 4) {
    const rest = sectors.slice(4);
    groups.push({
      name: '其他行业',
      color: palette[4],
      current: rest.reduce((n, s) => n + s.current, 0),
      weight: rest.reduce((n, s) => n + s.weight, 0),
      contribution: null,
    });
  }
  groups.push({
    name: '现金',
    color: palette[5],
    current: p.cash / p.equity,
    weight: p.selected.cash / p.selected.equity,
    contribution: null,
  });
  return (
    <Panel title="行业与现金分布" aside={<small>按各自时点权益</small>}>
      <div className="pf-mix">
        {(['current', 'weight'] as const).map((k) => (
          <div className="pf-stackrow" key={k}>
            <span>{k === 'current' ? '调整前' : '调整后'}</span>
            <div className="pf-stack" role="img" aria-label={groups.map((g) => g.name + pct(g[k])).join('、')}>
              {groups.map((g) => (
                <i
                  key={g.name}
                  style={{ width: g[k] * 100 + '%', background: g.color }}
                  title={g.name + ' ' + pct(g[k])}
                />
              ))}
            </div>
          </div>
        ))}
        <div className="pf-legend">
          {groups.map((g) => (
            <span key={g.name}>
              <i style={{ background: g.color }} />
              {g.name} <b>{pct(g.weight)}</b>
            </span>
          ))}
        </div>
      </div>
    </Panel>
  );
}
export function Construction({ plan: p, name, pick }: { pick: (m: Method) => void } & Props) {
  return (
    <>
      <div className="pf-build-grid">
        <Panel title="同一组合的配置比较" aside={<small>费用含佣金、卖出印花税和滑点</small>}>
          <div className="pf-methods">
            {p.methods.map((m) => (
              <button
                key={m.method}
                type="button"
                aria-pressed={p.selected.method === m.method}
                onClick={() => pick(m.method)}
              >
                <strong>{methods[m.method]}</strong>
                <span>
                  预计年化波动 <b>{pct(m.vol)}</b>
                </span>
                <span>
                  双向换手 <b>{pct(m.turnover)}</b>
                </span>
                <span>
                  调仓费用 <b>{yuan(m.cost)}</b>
                </span>
                {(m.blocked || m.breaches.length > 0) && (
                  <small>{m.blocked || m.breaches.join('、') + '超限'}</small>
                )}
              </button>
            ))}
          </div>
        </Panel>
        <PositionMix plan={p} />
      </div>
      <Panel title="从持仓到调仓" aside={<small>刻线为当前仓位 · 色条为调整后仓位</small>}>
        <Table
          columns={[
            '股票 / 行业',
            '持有 / 可卖',
            '策略目标',
            '约束后目标',
            '调整后仓位',
            '净调整股数',
            '费用（元）',
            '约束说明',
          ]}
          rows={p.stocks.map((s) => [
            <span className="pf-stock">
              {name(s.code)}
              <small>{s.sector}</small>
            </span>,
            fmt(s.shares, 0) + ' / ' + fmt(s.sellable, 0),
            pct(s.raw),
            pct(s.desired),
            <Bar prior={s.current} weight={s.weight} />,
            signed(s.delta),
            fmt(s.cost),
            s.reasons.join('、') || '—',
          ])}
        />
        {!p.stocks.length && <p>所选日两套策略均为空仓。</p>}
      </Panel>
    </>
  );
}
export function Capital({ plan: p, name }: Props) {
  return (
    <>
      <Panel title="策略资金分配" aside={<small>本金按初始预算分账，权益按所选日收盘估值</small>}>
        <Table
          columns={[
            '策略',
            '分配本金（元）',
            '当前权益（元）',
            '权益占比',
            '可用现金（元）',
            '累计费用（元）',
            '历史股数完成率',
            '目标买 / 卖（元）',
            '所需成交日¹',
          ]}
          rows={p.capital.map((s) => [
            '#' + s.version + ' ' + s.name,
            fmt(s.capital),
            fmt(s.equity),
            <Bar weight={s.weight} />,
            fmt(s.cash),
            fmt(s.fees),
            pct(s.completion),
            fmt(s.buyValue) + ' / ' + fmt(s.sellValue),
            fmt(s.liquidityDays),
          ])}
        />
        <p className="ds-note">¹ 按实测日成交量中位数和参与率估算每个策略最慢一笔所需的交易日，合并前计算。</p>
      </Panel>
      <Panel
        title="逐股合并买卖意图"
        aside={
          <small>
            共同选中 {p.overlap} 只 · 可抵消 {fmt(p.offset, 0)} 股
          </small>
        }
      >
        <Table
          columns={[
            '股票',
            ...p.capital.map((s) => '策略 #' + s.version + ' 意图'),
            '相抵股数',
            '合计意图',
            '组合最终调整',
          ]}
          rows={p.stocks.map((s) => [
            name(s.code),
            ...p.capital.map((a) => {
              const leg = s.legs.find((l) => l.version === a.version);
              return signed(leg ? leg.delta : 0);
            }),
            fmt(s.offset, 0),
            signed(s.netIntent),
            signed(s.delta),
          ])}
        />
        <p className="ds-note">正数为增持，负数为减持。组合最终调整还计入配置方法、共享现金、整手和风险预算。</p>
      </Panel>
    </>
  );
}
export function Risk({
  plan: p,
  name,
  limits,
}: { limits: { stockCap: number; industryCap: number; riskCap: number; momentumCap: number } } & Props) {
  const pairs: [string, string, string, string][] = [
    [
      '最大单股仓位',
      pct(Math.max(0, ...p.stocks.map((s) => s.current))),
      pct(Math.max(0, ...p.stocks.map((s) => s.weight))),
      pct(limits.stockCap),
    ],
    [
      '最大行业仓位',
      pct(Math.max(0, ...p.sectors.map((s) => s.current))),
      pct(Math.max(0, ...p.sectors.map((s) => s.weight))),
      pct(limits.industryCap),
    ],
    ['组合年化波动', pct(p.before.vol), pct(p.selected.vol), pct(limits.riskCap)],
    ['动量暴露（标准差）', fmt(p.before.momentum), fmt(p.selected.momentum), '±' + fmt(limits.momentumCap)],
  ];
  return (
    <div className="pf-grid">
      {p.comparison && <RiskComparisonPanel name={name} comparison={p.comparison} cap={limits.riskCap} />}
      <Panel
        title="约束与实际值"
        aside={
          <small>
            {p.selected.breaches.length
              ? p.selected.breaches.join('、') + '超限'
              : p.selected.vol == null || p.selected.momentum == null
                ? '部分风险缺少样本'
                : '计算值均在预算内'}
          </small>
        }
      >
        <Table columns={['约束', '调整前', '调整后', '上限']} rows={pairs} />
        <p className="ds-note">动量暴露按当日股票池内五日涨幅标准化后加权。零表示与池内均值一致。</p>
      </Panel>
      <Panel
        title="行业配置"
        aside={
          <small>
            已分类成分 {p.classified} / {p.pool.length}
          </small>
        }
      >
        <Table
          columns={['行业', '调整前', '调整后', '风险贡献']}
          rows={p.sectors.map((s) => [s.name, pct(s.current), <Bar weight={s.weight} />, pct(s.contribution)])}
        />
      </Panel>
      <Panel title="逐股风险贡献" aside={<small>按共同收盘收益估算组合方差</small>}>
        <Table
          columns={['股票', '资金权重', '风险贡献 · 调整前', '风险贡献 · 调整后']}
          rows={p.stocks.map((s) => [name(s.code), pct(s.weight), pct(s.priorRisk), pct(s.risk)])}
        />
      </Panel>
    </div>
  );
}
export function AttributionView({ plan: p, benchmark }: { plan: Plan; benchmark: string }) {
  const { current, proposed } = p.attribution;
  const effects = [
    ['allocation', '行业配置'],
    ['selection', '行业内选股'],
    ['interaction', '交互效应'],
    ['cost', '调仓成本'],
    ['active', '扣费后超额'],
  ] as const;
  const value = (key: (typeof effects)[number][0], n: number) => (key === 'cost' ? -n : n);
  return (
    <div className="pf-grid">
      <Panel
        title="超额收益分解"
        aside={
          <small>
            {p.day} → {proposed.end ?? '待收盘'}
          </small>
        }
      >
        <Table
          columns={['贡献项', '维持持仓', '当前方案']}
          rows={effects.map(([k, label]) => [
            label,
            ...[current, proposed].map((a) => (a.available ? <Difference value={value(k, a[k])} /> : '—')),
          ])}
        />
        {proposed.available && (
          <div className="pf-effects" aria-label="方案超额收益的来源">
            {effects
              .filter(([k]) => k !== 'active')
              .map(([k, label]) => {
                const n = value(k, proposed[k]);
                const max = Math.max(
                  ...effects.filter(([term]) => term !== 'active').map(([term]) => Math.abs(proposed[term])),
                  1e-8,
                );
                const width = (Math.abs(n) / max) * 49;
                return (
                  <div key={k}>
                    <small>{label}</small>
                    <span className="pf-axis">
                      <i
                        data-positive={n >= 0}
                        style={{ width: width + '%', left: (n < 0 ? 50 - width : 50) + '%' }}
                      />
                    </span>
                    <Difference value={n} />
                  </div>
                );
              })}
          </div>
        )}
        <p className="ds-note">
          基准为{benchmark}
          。按所选日收盘价估算调整，观察下一交易日收盘表现。归因权重和成本以期初权益为分母，现金收益按零计算。
        </p>
      </Panel>
      <Panel title="行业贡献明细" aside={<small>Brinson–Fachler · 单期</small>}>
        {proposed.available ? (
          <>
            <Table
              columns={['行业', '方案权重', '基准权重', '配置', '选股', '交互']}
              rows={proposed.rows.map((r) => [
                r.sector,
                pct(r.weight),
                pct(r.benchmark),
                ...[r.allocation, r.selection, r.interaction].map((v) => <Difference value={v} />),
              ])}
            />
            <p className="ds-note">
              方案费前收益 {pct(proposed.gross)} · 基准收益 {pct(proposed.benchmark)} · 费用占权益{' '}
              {pct(proposed.cost)}
            </p>
          </>
        ) : (
          <p>{proposed.reason}</p>
        )}
      </Panel>
    </div>
  );
}
