export type Sizing = {
  asOf: string; base: number; target: number; binding: string;
  indexReturn20: number | null; heldVolatility: number | null; targetVolatility: number | null;
  netEdge: number | null; annualVolatility: number;
};

const labels: Record<string, string> = {
  BASE: '沿用原仓位', MARKET: '弱市降仓', HELD: '现有持仓波动偏高', TARGET: '拟持组合波动偏高',
  EDGE: '预期收益扣费后不足', INCOMPLETE: '样本不足，按预设比例调整',
};

function percent(value: number | null, signed = false) {
  if (value == null) {
    return '样本不足';
  }
  return (signed && value > 0 ? '+' : '') + (value * 100).toFixed(signed ? 2 : 1) + '%';
}

export function ExposureDecision({ data }: { data: Sizing }) {
  return <div className="qt-sizing" aria-label="动态仓位决策">
    <strong>动态仓位 {percent(data.base)} → {percent(data.target)}</strong>
    <b>{labels[data.binding] ?? data.binding}</b>
    <span>沪深 300 近 20 日 {percent(data.indexReturn20, true)}</span>
    <span>年化波动 · 当前 {percent(data.heldVolatility)} / 调整前 {percent(data.targetVolatility)} / 目标 {percent(data.annualVolatility)}</span>
    {data.netEdge != null && <span>预计扣费收益 {percent(data.netEdge, true)}</span>}
  </div>;
}
