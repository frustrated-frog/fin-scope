import { useState } from 'react';
import { reactionQuestion } from './reactionQuestion';
import { ReactionExtended } from './ReactionExtended';
import { ReactionOverlaps } from './ReactionOverlaps';
import type { ReactionSample, RelatedEvent } from './reactionTypes';
import { dateTime, eventLabels, pathLabels, signed, sourceHref, statusLabels } from './reactionTypes';
import { ReactionEventContext } from './ReactionEventContext';
import { ReactionChart } from './ReactionChart';

export function ReactionDetail({ sample, busy, onRefresh, onArchive, onCompare, onResearch, onFollow, onOpen, hideContext }: {
  hideContext?: boolean;
  sample: ReactionSample;
  busy: boolean;
  onRefresh: () => void;
  onArchive: () => void;
  onCompare: () => void;
  onFollow: () => void;
  onOpen: (id: number) => void;
  onResearch?: (question: string) => void;
}) {
  const [overlaps, setOverlaps] = useState<RelatedEvent[]>();
  const calculation = sample.calculation;
  const profile = calculation?.profile;
  const href = sourceHref(sample.sourceUrl);
  return <div className="reaction-detail">
    <section className="rd-hero-card">
      <div className="reaction-detail-head">
        <div>
          <span className="rd-hero-eyebrow">{sample.eventType && eventLabels[sample.eventType]} · {sample.instrumentName} {sample.instrumentCode}</span>
          <h4>{sample.title}</h4>
        </div>
        <div className="reaction-actions">
          <button disabled={busy} aria-pressed={Boolean(sample.followed)} onClick={onFollow}>{sample.followed ? '取消关注' : '关注事件'}</button>
          {sample.state === 'OBSERVING' && <button disabled={busy} onClick={onRefresh}>更新此样本</button>}
          {calculation && <button onClick={onCompare}>查看历史对照</button>}
          <button disabled={busy} onClick={onArchive}>{sample.state === 'ARCHIVED' ? '恢复观察' : '归档样本'}</button>
        </div>
      </div>
      {(sample.summary?.length ?? 0) > 240
        ? <details className="io-article"><summary>展开完整材料 · {sample.summary?.length} 字</summary><p>{sample.summary}</p></details>
        : <p className="rd-hero-summary">{sample.summary || '来源未提供摘要。'}</p>}
      <div className="reaction-facts">
        <div><span>信息公开</span><strong>{dateTime(sample.publishedAt)}</strong></div>
        <div><span>系统首次捕获</span><strong>{dateTime(sample.firstCapturedAt)}</strong></div>
        <div><span>登记观察</span><strong>{dateTime(sample.registeredAt)}</strong></div>
      </div>
      {sample.eventType === 'POLICY' && <p className="reaction-warning">仅确认公司业务与政策方向相关。是否符合具体条件、是否获得支持，仍需查证。</p>}
      <div className="rd-hero-foot">
        <p className="reaction-note">{sample.relationNote}{sample.historicalBackfill && ' · 历史补录：公开日期早于登记日期。'}</p>
        {href ? <a className="rd-source-link" href={href} target="_blank" rel="noreferrer">查看原始来源 ↗</a>
          : <p className="reaction-note">原始来源链接不可用，已保留登记时的文字快照。</p>}
      </div>
    </section>
    {sample.refreshError && <p className="reaction-warning" role="status">{sample.refreshError} 最近尝试：{dateTime(sample.lastAttemptAt)}</p>}
    {!calculation ? <p className="reaction-empty">尚无可核验的行情结果。缺少交易日历或基准日价格时不计算收益。</p> : <>
      <ReactionOverlaps rows={overlaps} setRows={setOverlaps} sample={sample} onOpen={onOpen} />
      {calculation.warnings.filter(item => item.includes('盘中') || item.includes('备用来源')).map(warning =>
        <p key={warning} className="reaction-warning">{warning}</p>)}
      {profile && <section className="reaction-profile" aria-label="三阶段反应画像">
        <header className="reaction-profile-header">
          <div><span className="reaction-profile-eyebrow">EVENT RESPONSE · 交易日观察</span>
            <h5>从事前到现在</h5><p>{profile.summary}</p></div>
          <span className={`reaction-profile-status${profile.windowEnded ? ' is-complete' : ''}`}>
            <i aria-hidden="true" />{profile.windowEnded ? '观察已结束' : '持续观察中'}
          </span>
        </header>
        <div className="reaction-phases">
          <article className="reaction-phase is-ready">
            <div className="reaction-phase-heading"><span className="reaction-phase-number">01</span><h6>事前走势</h6><span className="reaction-phase-period">前 5 个交易日</span></div>
            <span className="reaction-phase-label">个股累计涨跌</span>
            <strong className="reaction-phase-value" data-sign={profile.beforeStockPct == null ? undefined : Math.sign(profile.beforeStockPct) || undefined}>{signed(profile.beforeStockPct)}<span>%</span></strong>
            <dl className="reaction-phase-metrics">
              <div><dt>同期基准</dt><dd data-sign={profile.beforeBenchmarkPct == null ? undefined : Math.sign(profile.beforeBenchmarkPct) || undefined}>{signed(profile.beforeBenchmarkPct, '%')}</dd></div>
              <div><dt>相对基准</dt><dd data-sign={profile.beforeRelativePp == null ? undefined : Math.sign(profile.beforeRelativePp) || undefined}>{signed(profile.beforeRelativePp, ' pp')}</dd></div>
            </dl>
          </article>
          <article className={`reaction-phase${profile.firstRelativePp != null ? ' is-ready' : ' is-pending'}`}>
            <div className="reaction-phase-heading"><span className="reaction-phase-number">02</span><h6>首日反应</h6><span className="reaction-phase-period">首个交易日</span></div>
            <span className="reaction-phase-label">相对基准表现</span>
            {profile.firstRelativePp != null
              ? <strong className="reaction-phase-value" data-sign={Math.sign(profile.firstRelativePp) || undefined}>{signed(profile.firstRelativePp)}<span>pp</span></strong>
              : <div className="reaction-phase-wait"><span aria-hidden="true">◷</span><strong>等待首日数据</strong><small>收盘后更新价格反应</small></div>}
            <dl className="reaction-phase-metrics">
              <div><dt>成交量 / 事前均量</dt><dd>{profile.firstVolumeRatio != null ? `${profile.firstVolumeRatio.toFixed(2)} 倍` : '待更新'}</dd></div>
            </dl>
          </article>
          <article className={`reaction-phase${profile.currentRelativePp != null ? ' is-ready' : ' is-pending'}`}>
            <div className="reaction-phase-heading"><span className="reaction-phase-number">03</span><h6>后续路径</h6><span className="reaction-phase-period">已观察 {profile.observedSessions} 日</span></div>
            <span className="reaction-phase-label">当前相对表现</span>
            {profile.currentRelativePp != null
              ? <strong className="reaction-phase-value" data-sign={Math.sign(profile.currentRelativePp) || undefined}>{signed(profile.currentRelativePp)}<span>pp</span></strong>
              : <div className="reaction-phase-wait"><span aria-hidden="true">⌁</span><strong>等待路径形成</strong><small>持续跟踪后续交易日</small></div>}
            {profile.currentRelativePp != null ? <dl className="reaction-phase-metrics">
              <div><dt>阶段最高{profile.peakSession != null ? ` · 第 ${profile.peakSession} 日` : ''}</dt><dd data-sign={profile.peakRelativePp == null ? undefined : Math.sign(profile.peakRelativePp) || undefined}>{signed(profile.peakRelativePp, ' pp')}</dd></div>
              <div><dt>高点回吐</dt><dd>{signed(profile.givebackPp, ' pp')}</dd></div>
              <div><dt>收盘最大回撤</dt><dd data-sign={profile.maxDrawdownPct != null && profile.maxDrawdownPct < 0 ? -1 : undefined}>{signed(profile.maxDrawdownPct, '%')}</dd></div>
            </dl> : <div className="reaction-phase-progress" aria-label={`已观察 ${profile.observedSessions} 个交易日，目标 5 日`}>
              {Array.from({ length: 5 }, (_, index) => <span key={index} className={index < profile.observedSessions ? 'is-observed' : ''} />)}
              <small>{profile.observedSessions} / 5 日</small>
            </div>}
          </article>
        </div>
        <footer className="reaction-profile-footnote">
          <span className="reaction-profile-quality"><i aria-hidden="true" />{profile.dataComplete ? '逐日数据完整' : profile.hasGaps ? '含缺失数据' : '等待后续交易日'}</span>
          <p>{profile.hasGaps ? '已知点之间的回撤仅供参考。' : ''}成交量以事前五日均量为基准；价格路径不代表新闻的因果影响。</p>
        </footer>
      </section>}
      <ReactionChart series={[
        { label: sample.instrumentName || sample.instrumentCode, metric: 'stockReturnPct', points: calculation.points, color: 'var(--rd-cyan, #5ee7ff)' },
        { label: '沪深300', metric: 'benchmarkReturnPct', points: calculation.points, color: 'var(--rd-violet, #a79bff)' }
      ]} />
      <p className="reaction-path-label">{pathLabels[calculation.pathType]}<span>起点 {calculation.baselineDate} 收盘 · 首个反应交易日 {calculation.firstSession}</span></p>
      <div className="reaction-window-grid">{calculation.windows.map(window => {
        const ready = window.status === 'READY' && window.relativeReturnPp != null;
        const sign = ready ? Math.sign(window.relativeReturnPp!) : 0;
        const mag = ready ? Math.min(50, (Math.abs(window.relativeReturnPp!) / 10) * 50) : 0;
        return <article key={window.sessions} className={ready ? 'is-ready' : 'is-pending'}>
          <span>事件后 {window.sessions} 个交易日 · 截至 {window.endDate}</span>
          <strong data-sign={sign || undefined}>{window.status === 'READY' ? signed(window.relativeReturnPp, ' pp') : statusLabels[window.status]}</strong>
          <div className="rd-win-meter" aria-hidden="true">
            <i className="rd-win-zero" />
            {ready && <b className={sign >= 0 ? 'is-up' : 'is-down'} style={sign >= 0 ? { left: '50%', width: `${mag}%` } : { right: '50%', width: `${mag}%` }} />}
          </div>
          <small>个股 {signed(window.stockReturnPct, '%')} / 沪深300 {signed(window.benchmarkReturnPct, '%')}</small>
        </article>;
      })}</div>
      {!sample.excluded && <ReactionExtended key={'extended-' + sample.id} sample={sample} />}
      {onResearch && !sample.excluded && <div className="io-research">
        <button className="reaction-research" onClick={() => onResearch(reactionQuestion(sample, overlaps))}>把这个差异带入研究 →</button>
        <small>带入来源角色、同期披露和已收盘窗口，确认问题后再启动研究。</small>
      </div>}
      <details className="reaction-method"><summary>逐日数据与计算口径</summary>
        <p>所有时间为北京时间。股票使用同批前复权收盘价；相对表现 = 个股累计收益 − 沪深300同期累计收益（百分点）。窗口按交易所交易日固定，不随个股停牌顺延。</p>
        <p>“优势保留／回吐／后续走强”等标签仅在五日窗口完整后生成。阶段最高相对表现 ≥ 2pp、至五日回落 ≥ 2pp 标记回吐；收盘最大回撤 ≥ 5%、低点早于当前且从低点回升 ≥ 2%，在数据无缺口时标记下探后修复；否则保留首日一半以上优势标记优势保留。首日绝对相对表现 &lt; 1pp、五日 ≥ 2pp 标记后续走强；其余五日 ≤ −2pp 标记相对走弱。</p>
        <p>计算时间 {dateTime(calculation.calculatedAt)} · 个股行情截至 {calculation.stockAsOf} · 基准行情截至 {calculation.benchmarkAsOf}</p>
        <p>行情来源：{calculation.stockSource} / {calculation.benchmarkSource} · 质量：{calculation.stockQuality} / {calculation.benchmarkQuality} · 方法：{calculation.methodVersion}</p>
        <ul>{calculation.warnings.map((warning, index) => <li key={index}>{warning}</li>)}</ul>
        <div className="reaction-table-scroll"><table><thead><tr><th>交易日</th><th>偏移</th><th>收盘价</th><th>前复权收盘价</th><th>成交量（源单位）</th><th>成交额（源单位）</th><th>个股 %</th><th>基准 %</th><th>相对 pp</th><th>状态</th></tr></thead><tbody>
          {calculation.points.map(point => <tr key={point.session}><td>{point.tradeDate}</td><td>{point.session > 0 ? '+' : ''}{point.session}</td><td>{point.close ?? '—'}</td><td>{point.adjustedClose ?? '—'}</td><td>{point.volume?.toLocaleString() ?? '—'}</td><td>{point.amount?.toLocaleString() ?? '—'}</td><td>{signed(point.stockReturnPct)}</td><td>{signed(point.benchmarkReturnPct)}</td><td>{signed(point.relativeReturnPp)}</td><td>{statusLabels[point.status]}</td></tr>)}
        </tbody></table></div>
      </details>
    </>}
    {!hideContext && <ReactionEventContext sample={sample} onOpen={onOpen} />}
  </div>;
}
