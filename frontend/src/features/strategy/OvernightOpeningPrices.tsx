import { percent } from './OvernightHorizons';
import type { OpeningPriceCheck, OpeningRow } from './overnightTailSelectionTypes';

const models = [
  ['probability', '主预测'], ['moveBlendProbability', '原融合'],
  ['ceilingBlendProbability', '上限校正'], ['resolutionProbability', '量价校准 · 试验'],
  ['flatHistoryProbability', '个股平盘修正 · 试验'],
] as const;
const missing = { NO_MARK: '缺十点价', INVALID_MARK: '价格核验失败', EX_DATE: '除权日剔除' };
const sources = { EASTMONEY_5M_RAW: '东方财富', SINA_5M_RAW: '新浪' };

export function OvernightOpeningPrices({ rows, check }: { rows: OpeningRow[]; check: OpeningPriceCheck }) {
  const byCode = new Map(rows.map(row => [row.code, row]));
  const main = check.scores.probability;
  return <details className="on-check-more on-check-actions">
    <summary>十点实价核对 · 有效价格 {check.samples} / {check.quotes}
      <span>{main ? `主预测命中 ${main.correct} / ${main.samples} · 漏涨 ${main.up - main.hits} · 误报 ${main.falseAlarms}` : '暂无有效十点价'}
        {check.withoutTradeLabel > 0 && ` · 缺交易结算 ${check.withoutTradeLabel}`}
        {check.directionChanges > 0 && ` · 与结算方向不同 ${check.directionChanges}`}</span>
    </summary>
    <p>仅核对所选原榜当日 09:35 至 10:00 价格。缺十点价 {check.missing}，核验失败 {check.invalid}，除权剔除 {check.exDates}。
      已核除权 {check.verified}，待核 {check.samples - check.verified}。单一成交价 {check.onePrice} 条可核对方向，不补交易结算。</p>
    {main && <table aria-label="当日十点实价方向"><thead><tr>
      <th>预测</th><th>命中 / 样本</th><th>全猜上涨</th><th>全猜未涨</th><th>抓涨</th><th>漏涨</th>
      <th>误报</th><th>Brier</th><th>除权已核命中</th>
    </tr></thead><tbody>{models.map(([key, name]) => {
      const score = check.scores[key];
      const verified = check.verifiedScores[key];
      return score && <tr key={key}><th scope="row">{name}</th>
        <td>{score.correct} / {score.samples}</td><td>{score.up}</td><td>{score.samples - score.up}</td>
        <td>{score.hits}</td><td>{score.up - score.hits}</td><td>{score.falseAlarms}</td><td>{score.brier.toFixed(4)}</td>
        <td>{verified ? `${verified.correct} / ${verified.samples}` : '—'}</td>
      </tr>;
    })}</tbody></table>}
    <div className="on-check-scroll"><table aria-label="逐股十点实价"><thead><tr>
      <th>股票</th><th>09:35 / 元</th><th>10:00 / 元</th><th>实价涨跌</th><th>主预测</th>
      <th>十点来源 · 冻结时刻</th><th>除权核验</th><th>与交易结算对照</th>
    </tr></thead><tbody>{check.rows.map(mark => {
      const row = byCode.get(mark.code);
      if (!row || row.close == null || row.probability == null) {
        return null;
      }
      const stock = <th scope="row"><small>{mark.code}</small>{row.name}</th>;
      const opening = <td>{row.close.toFixed(2)}</td>;
      if (mark.status !== 'PRICED') {
        return <tr key={mark.code}>{stock}{opening}<td colSpan={6}>{missing[mark.status]}</td></tr>;
      }
      const change = mark.end / row.close - 1;
      const call = row.probability > .5;
      return <tr key={mark.code}>{stock}{opening}
        <td>{mark.end.toFixed(2)}{mark.onePrice && <small> 单一价</small>}</td>
        <td data-change={Math.sign(change)}>{percent(change)}</td>
        <td>{call === mark.up ? '命中' : call ? '误报' : '漏涨'}</td>
        <td>{sources[mark.source]} · {mark.frozenAt.slice(11, 19)}</td><td>{mark.verified ? '已核' : '待核'}</td>
        <td>{row.status !== 'SETTLED' ? '缺交易结算' : mark.directionChanged ? '方向不同' : '方向一致'}</td>
      </tr>;
    })}</tbody></table></div>
  </details>;
}
