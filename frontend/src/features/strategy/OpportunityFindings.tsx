import { useState } from 'react';
import { num, pct, type Result } from './opportunityView';

const pp = (v?: number) => (v == null ? '—' : (v > 0 ? '+' : '') + (100 * v).toFixed(2));
const columns = (names: string[]) => (
  <thead>
    <tr>
      {names.map((n) => (
        <th key={n}>{n}</th>
      ))}
    </tr>
  </thead>
);

export function OpportunityFindings({ data }: { data: Result }) {
  const [phase, choose] = useState('检验');
  const batches = data.comparison ?? [],
    session = data.sessionResearch;
  if (!batches.length && !session?.families?.length) {
    return null;
  }
  const paired = batches.filter((b) => b.phase === phase);
  const v1 = paired.find((b) => b.version === 'V1'),
    v2 = paired.find((b) => b.version === 'V2');
  const keys = Object.keys(v1?.timing.buckets ?? {});
  const rows =
    session?.families?.filter((f) => f.phase === phase).sort((a, b) => b.key.localeCompare(a.key)) ?? [];
  return (
    <section className="ot-studies">
      <div className="ot-heading">
        <div>
          <small>STRATEGY RESEARCH</small>
          <h3>反转收益从哪里来</h3>
        </div>
        <span>
          {paired[0]?.start} — {paired[0]?.end}　{paired[0]?.days ?? '—'} 个交易日
        </span>
        <label>
          研究分期{' '}
          <select value={phase} onChange={(e) => choose(e.target.value)}>
            <option>检验</option>
            <option>开发</option>
          </select>
        </label>
      </div>
      <div className="ot-grid">
        <section className="rw-panel">
          <header>
            <h4>A06 · 同条件组合回测</h4>
            <span>独立本金各 {num(paired[0]?.capital)} 元</span>
          </header>
          <table>
            {columns(['策略', '扣费收益', '相对沪深300 / pp', '最大回撤', '佣税 / 元', '成交笔数'])}
            <tbody>
              {paired.map((b) => (
                <tr key={b.version}>
                  <th>
                    {b.version} · {b.version === 'V1' ? '两日反转' : '回踩确认'}
                  </th>
                  <td>{pct(b.net)}</td>
                  <td>{pp(b.excess)}</td>
                  <td>{pct(-b.dd)}</td>
                  <td>{num(b.fees)}</td>
                  <td>{b.fills}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {v1 && v2 && (
            <p>
              V2 相对 V1 的扣费收益差 <b>{pp(v2.net - v1.net)} 个百分点</b>
              。两者使用同一历史区间、未复权交易价格、整手和 T+1 约束。
            </p>
          )}
          {paired.some((b) => b.corporate > 0) && (
            <p>该期 V1 原账本跨过疑似除权息日，相关权益未补记，比较时请计入这项限制。</p>
          )}
          {!!data.exitComparison?.length && (
            <details>
              <summary>仅改变退出方式的组合对照</summary>
              <table>
                {columns(['退出规则', '扣费收益', '最大回撤', '佣税 / 元', '成交笔数'])}
                <tbody>
                  {data.exitComparison
                    .filter((x) => x.phase === phase)
                    .map((x) => (
                      <tr key={x.label}>
                        <th>{x.label}</th>
                        <td>{pct(x.net)}</td>
                        <td>{pct(-x.dd)}</td>
                        <td>{num(x.fees)}</td>
                        <td>{x.fills}</td>
                      </tr>
                    ))}
                </tbody>
              </table>
              <p>
                三组均沿用 V2 排序、回踩入场、T+1
                及共同止损。次日方案须等到首根完整五分钟行情后发出卖单，实际撮合时间晚于开盘。
              </p>
            </details>
          )}
          <h5>各时段对期初本金的贡献 / 百分点</h5>
          <table>
            {columns(['时段', 'V1', 'V2', '差额'])}
            <tbody>
              {keys.map((k) => (
                <tr key={k}>
                  <th>{k}</th>
                  <td>{pp(v1?.timing.buckets[k])}</td>
                  <td>{pp(v2?.timing.buckets[k])}</td>
                  <td>
                    {v2?.timing.buckets[k] != null && v1
                      ? pp(v2.timing.buckets[k] - v1.timing.buckets[k])
                      : '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <p>
            各时段按实际模拟持仓和成交计价，佣税另扣。
            {paired.length === 2 && paired.every((b) => b.timing.complete)
              ? '两份分解均已与期末组合权益核对。'
              : '部分时段缺少估值，贡献未完全核对。'}
          </p>
        </section>
        <section className="rw-panel">
          <header>
            <h4>A06 · 哪些特征区分了反转机会</h4>
            <span>当日候选横截面</span>
          </header>
          <table>
            {columns(['特征', '日均秩相关', '强组减弱组 / pp', '有效日', '机会数'])}
            <tbody>
              {session?.factors
                ?.filter((f) => f.phase === phase)
                .map((f) => (
                  <tr key={f.label}>
                    <th>{f.label}</th>
                    <td>{f.ic == null ? '—' : f.ic.toFixed(3)}</td>
                    <td>{pp(f.spread)}</td>
                    <td>{f.days}</td>
                    <td>{f.candidates}</td>
                  </tr>
                ))}
            </tbody>
          </table>
          <p>
            比较特征排序与后续三日开盘收益的相关性。仅统计至少有三只到期候选的日期，强弱组各取约三分之一。样本较短，评分权重未据此调整。
          </p>
          <details>
            <summary>比较开盘、缩量回踩和放量突破的入场时点</summary>
            <table>
              {columns(['入场', '退出', '样本', '扣费均值', '同批开盘买入'])}
              <tbody>
                {session?.entries
                  ?.filter((e) => e.phase === phase)
                  .map((e) => (
                    <tr key={e.mode + e.exit}>
                      <th>{e.mode}</th>
                      <td>{e.exit}</td>
                      <td>{e.n}</td>
                      <td>{pct(e.net)}</td>
                      <td>{pct(e.baseline)}</td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </details>
        </section>
      </div>
      <section className="rw-panel">
        <header>
          <h4>新策略研究 · A11 与 A08</h4>
          <span>{phase}期 · 先计算当日入选均值，再按交易日等权</span>
        </header>
        <table>
          {columns([
            '研究方向',
            '交易日',
            '完成 / 入选',
            '盘中毛收益',
            '隔夜贡献',
            '扣费均值',
            '相对同期股票池 / pp',
          ])}
          <tbody>
            {rows.map((r) => (
              <tr key={r.key}>
                <th>
                  {r.key} · {r.key === 'A11' ? '隔夜与盘中收益' : '行业残差动量'}
                </th>
                <td>{r.days}</td>
                <td>
                  {r.priced} / {r.selected}
                </td>
                <td>{pct(r.daypart)}</td>
                <td>{pct(r.night)}</td>
                <td>{pct(r.net)}</td>
                <td>{pp(r.excess)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p>
          每天取排名前三的股票，次日开盘买入，再下一交易日开盘退出。按每笔 3,333
          元估算往返成本，停牌或缺价的信号不参与收益均值，表中保留入选总数。均值不作复利累计。这两项研究均未启动模拟账户。
        </p>
      </section>
    </section>
  );
}
