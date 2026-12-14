type Block = { start: string; end: string; days: number; net: number; control: number; benchmark: number };
export type Validation = {
  mechanism: 'inflow' | 'rotation' | 'reversal';
  complete?: number;
  screened?: number;
  blocks: Block[];
  forward: { days: number; windows: Block[]; reason?: string | null };
};

const explanation = {
  inflow: '历史资金流为事后补取，取决策日前三个连续交易日。模拟使用独立留存的资金流。',
  rotation: '行业按当时可得的名单划分，以成交额扩张衡量交易活跃度，不能直接推断资金净流向。',
  reversal: '排除近期披露及已知营收、净利润负增长，仍可能遇到报表以外的突发利空。',
};

function change(value: number, spread = false) {
  return <span className={value > 0 ? 'positive' : value < 0 ? 'negative' : undefined}>
    {value > 0 && '+'}{(100 * value).toFixed(2)}{!spread && '%'}
  </span>;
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
      <span>{explanation[data.mechanism]}</span>
    </div>}
    {live && data.forward.reason && <div className="tr-line">{data.forward.reason} · 已记录 {data.forward.days} 个收盘日</div>}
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
