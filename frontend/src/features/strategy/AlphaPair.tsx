import { useState } from 'react';
import { TerminalSeries } from './TerminalSeries';
type Arm = 'fixed' | 'managed';
type Book = {
  cash: number;
  fees: number;
  fills: number;
  positions: Record<string, { lots: [string, number][]; mark: number; name: string }>;
};
type Order = {
  code: string;
  name: string;
  side: string;
  note: string;
  maxShares: number;
  action?: string;
  quantity?: number;
  price?: number;
  reason?: string;
};
type Plan = {
  day: string;
  status: string;
  asOf?: string;
  count?: number;
  candidates?: { code: string; name: string; sector: string; signal: string; price: number }[];
  frozen?: string;
  arms?: Record<
    Arm,
    { state: string; reason: string; orders: Order[]; targets: Record<string, number>; book: Book }
  >;
  execution?: Record<Arm, { events: Order[]; book: Book }>;
};
type Point = {
  day: string;
  fixed: number;
  managed: number;
  gap: number;
  change: number;
  index: number;
  rolling: Record<Arm, number> | null;
  contributions: Record<string, number>;
  fixedStale: string[];
  managedStale: string[];
};
export type Pair = {
  first: string;
  status: string;
  created: string;
  spec: { title: string };
  books: Record<Arm, Book>;
  plans: Record<string, Plan>;
  preview?: Plan;
  curve: Point[];
  indexBase?: number;
};
const money = (v: number) => v.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const signed = (v: number) => (v > 0 ? '+' : '') + v.toFixed(2);
const names: Record<Arm, string> = { fixed: '固定规则', managed: 'AI 配置' };
const arms: Arm[] = ['fixed', 'managed'];
export function AlphaPair({ pair }: { pair: Pair | null | undefined }) {
  const [day, setDay] = useState('');
  const dates = Object.keys(pair?.plans ?? {})
    .sort()
    .reverse();
  const [cursor, choose] = useState(-1);
  if (!pair) {
    return <p>尚未读取到 A03 研究账户。</p>;
  }
  const id = day || dates[0] || 'preview';
  const plan = id === 'preview' ? pair.preview : pair.plans[id];
  const curve = pair.curve;
  const last = curve[curve.length - 1];
  const point = curve.find((v) => v.day === id);
  const fixed = plan?.arms?.fixed.targets ?? {};
  const managed = plan?.arms?.managed.targets ?? {};
  const codes = Array.from(new Set([...Object.keys(fixed), ...Object.keys(managed)]));
  const different = codes.filter((c) => (fixed[c] ?? 0) !== (managed[c] ?? 0));
  const stock = (c: string) => plan?.candidates?.find((r) => r.code === c)?.name ?? c;
  return (
    <section className="desk-study alpha-lab" aria-label="A03 配对研究">
      <article>
        <header>
          <strong>A03 · 同一选股信号，两套资金配置</strong>
          <span>独立研究模拟 · 每组 ¥ 10,000 · 沪深 300</span>
        </header>
        <p>
          开户于 {pair.created.slice(0, 16).replace('T', ' ')}，首个可交易日 {pair.first}。最多 3 只，每行业 1
          只，单股买入上限 1/3。两组共用整手、税费、T+1、20 日退出和 6% 止损约束，组合回撤达到 10% 后停止买入。
          {pair.status}
        </p>
        <div className="al-kpi">
          {arms.map((k) => (
            <div key={k}>
              {names[k]} · 最近收盘权益<b>¥ {money(last?.[k] ?? 10000)}</b>
            </div>
          ))}
          <div>
            AI 减固定 · 累计<b>{signed(last?.gap ?? 0)} 元</b>
          </div>
          <div>
            已估值交易日<b>{curve.length} 天</b>
          </div>
          <div>
            AI 滚动 12 月超额<b>{last?.rolling ? signed(last.rolling.managed) + ' pp' : '样本未满'}</b>
          </div>
          <div>
            同期超额目标<b>+50 pp</b>
          </div>
        </div>
      </article>
      <article>
        <header>
          <strong>决策与成交对照</strong>
          <select aria-label="选择决策日" value={id} onChange={(e) => setDay(e.target.value)}>
            {dates.map((d) => (
              <option key={d}>{d}</option>
            ))}
            <option value="preview">开户演练（不执行）</option>
          </select>
        </header>
        <p>
          {plan
            ? [
                plan.status,
                plan.asOf && '信号收盘日 ' + plan.asOf,
                plan.count != null && '正分候选 ' + plan.count + ' 只',
              ]
                .filter(Boolean)
                .join(' · ')
            : '等待生成首个方案'}
          。每组从可负担的同一排名中选择，最多看前 20 只新标的，保留已有持仓供复核。
        </p>
      </article>
      {plan?.arms && (
        <article>
          <header>
            <strong>
              {different.length ? '两组目标持仓有 ' + different.length + ' 处分歧' : '两组目标持仓一致'}
            </strong>
            <span>目标股数 · 固定规则 / AI 配置</span>
          </header>
          <p>
            {(different.length ? different : codes)
              .map((c) => stock(c) + ' ' + (fixed[c] ?? 0) + ' / ' + (managed[c] ?? 0) + ' 股')
              .join('　·　') || '两组均保留现金'}
          </p>
          <details>
            <summary>查看候选排名与选股信号（前 {plan.candidates?.length ?? 0} 只）</summary>
            <div className="al-scroll">
              <table>
                <thead>
                  <tr>
                    <th>排名与证券</th>
                    <th>行业</th>
                    <th>前收盘</th>
                    <th>选股信号</th>
                  </tr>
                </thead>
                <tbody>
                  {plan.candidates?.map((r, i) => (
                    <tr key={r.code}>
                      <td>
                        {i + 1} · {r.name} {r.code}
                      </td>
                      <td>{r.sector}</td>
                      <td>{money(r.price)}</td>
                      <td>{r.signal}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        </article>
      )}
      <div className="al-grid">
        {arms.map((k) => {
          const b = plan?.arms?.[k],
            events = plan?.execution?.[k]?.events,
            book = plan?.execution?.[k]?.book ?? b?.book;
          return (
            <article key={k}>
              <header>
                <strong>{names[k]}</strong>
                <span>{b?.state ?? '尚无决策'}</span>
              </header>
              <p>{b?.reason ?? '无已冻结决策'}</p>
              {b && (
                <>
                  <div className="al-scroll">
                    <table>
                      <thead>
                        <tr>
                          <th>证券</th>
                          <th>操作</th>
                          <th>申报 / 成交（股）</th>
                          <th>状态</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(events ?? b.orders).map((o) => (
                          <tr key={o.code}>
                            <td>
                              {o.name} {o.code}
                              <small style={{ whiteSpace: 'normal' }}>{o.reason ?? o.note}</small>
                            </td>
                            <td>{o.side === 'SELL' ? '卖出' : '买入'}</td>
                            <td>
                              {o.maxShares} / {o.quantity ?? '—'}
                            </td>
                            <td>{o.action ?? (id === 'preview' ? '仅演练' : '待撮合')}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  {!b.orders.length && <p>没有委托，保持现金或原持仓。</p>}
                </>
              )}
              {book && (
                <footer>
                  现金 ¥ {money(book.cash)} · 累计税费 ¥ {money(book.fees)} · {book.fills} 笔成交
                  <small>
                    持仓{' '}
                    {Object.values(book.positions)
                      .map((p) => p.name + ' ' + p.lots.reduce((s, l) => s + l[1], 0) + '股')
                      .join(' / ') || '空仓'}
                  </small>
                </footer>
              )}
            </article>
          );
        })}
      </div>
      {point && (
        <article>
          <header>
            <strong>
              {point.day} · 当日差额 {signed(point.change)} 元
            </strong>
            <span>AI 减固定，含税费</span>
          </header>
          <p>
            {Object.entries(point.contributions)
              .filter(([, n]) => n !== 0)
              .map(([c, n]) => c + ' ' + signed(n) + ' 元')
              .join(' / ') || '两组无当日损益差异'}
          </p>
          {[...point.fixedStale, ...point.managedStale].length > 0 && <small>部分证券沿用上次估值</small>}
        </article>
      )}
      <article>
        {last ? (
          <TerminalSeries
            title="收盘累计收益 · 含税费"
            labels={curve.map((p) => p.day)}
            lines={[
              ...arms.map((k, i) => ({
                name: names[k],
                color: i ? '#51c6d6' : '#ac9deb',
                values: curve.map((p) => p[k] / 10000 - 1),
              })),
              {
                name: '沪深 300',
                dashed: true,
                color: '#99acbf',
                values: curve.map((p) => p.index / (pair.indexBase ?? p.index) - 1),
              },
            ]}
            baseline={0}
            height={185}
            selected={cursor < 0 ? curve.length - 1 : cursor}
            onPick={choose}
            format={(v) => signed(v * 100) + '%'}
          />
        ) : (
          <p>尚无前向收盘记录。首个交易日完成估值后展示两组净值和基准。</p>
        )}
      </article>
    </section>
  );
}
