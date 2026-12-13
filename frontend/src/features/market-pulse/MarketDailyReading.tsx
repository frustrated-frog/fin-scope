import { MarketSnapshot } from './MarketSnapshot';
import { useMarketReading } from './useMarketReading';
import type { ReadingFact, ReadingPoint } from './useMarketReading';
import type { MarketPulseWorkspace } from './marketPulseTypes';
import './MarketPulseTerminal.css';

export type { MarketReading } from './useMarketReading';

export function MarketDailyReading({ workspace, dates, onLoad, onOpenPanorama, onOpenSector, onOpenBreadth, onRefresh, refreshing }: {
  workspace: MarketPulseWorkspace; dates: string[]; onLoad: (date: string) => void;
  onOpenSector?: (code: string) => void; onOpenPanorama: () => void; onOpenBreadth: () => void; onRefresh?: () => void; refreshing?: boolean;
}) {
  const date = workspace.businessDate ?? '';
  const { reading, error, sending, generate, reload } = useMarketReading(date, workspace.generatedAt);
  const report = reading?.status === 'READY' && workspace.qualityStatus !== 'STALE' ? reading.report : undefined;
  const facts = new Map((reading?.facts ?? []).map(fact => [fact.id, fact]));

  function evidence(ids: string[]) {
    const selected = ids.map(id => facts.get(id)).filter((fact): fact is ReadingFact => Boolean(fact));
    return selected.length ? (
      <details className="mdr-facts">
        <summary>核对依据 <span>{selected.length}</span></summary>
        <ul>{selected.map(fact => <li key={fact.id}><small>{fact.businessDate} · {fact.label}</small><span>{fact.value}</span></li>)}</ul>
      </details>
    ) : null;
  }

  function point(item: ReadingPoint, index: number, prefix: string) {
    return (
      <article key={`${item.title}-${index}`} className="mdr-point">
        <div className="mdr-point-head">
          <span className="mdr-point-code" aria-hidden="true">{prefix}-{String(index + 1).padStart(2, '0')}</span>
          <h4>{item.title}</h4>
        </div>
        <p>{item.detail}</p>
        {evidence(item.factIds)}
      </article>
    );
  }

  return (
    <div className="mdr-workspace" aria-label="每日市场速读">
      <MarketSnapshot workspace={workspace} dates={dates} onLoad={onLoad} onOpenSector={onOpenSector}
        onOpenBreadth={onOpenBreadth} onRefresh={onRefresh} refreshing={refreshing} />
      <section className="mdr-thesis" aria-label={report ? 'AI市场研判' : '规则市场速读'}>
        <div className="mdr-thesis-meta">
          <span>{report ? report.stateLabel : '规则速读'}</span>
          <small>{date} · {report ? 'AI 综合研判' : '基于已保存市场快照'}</small>
        </div>
        <h3>{report?.headline ?? workspace.dailyReview?.headline ?? workspace.regime?.explanation ?? '等待当日市场快照'}</h3>
        <p>{report?.summary ?? workspace.dailyReview?.breadthConclusion ?? '可先展开全景与市场宽度，核对当天的事实。'}</p>
        <footer>
          <span>{report ? `研判依据截至 ${reading?.asOf?.replace('T', ' ').slice(0, 16) ?? date}${reading?.message ? ' · ' + reading.message : ''}` : reading?.status === 'DISABLED' ? '规则速读 · 可继续核对原始数据' : '规则结论基于当日市场快照'}</span>
          <div className="mdr-thesis-links">
            <button type="button" onClick={onOpenPanorama}>核对市场全景 <span aria-hidden="true">↗</span></button>
            <button type="button" onClick={onOpenBreadth}>查看市场宽度 <span aria-hidden="true">↗</span></button>
          </div>
        </footer>
      </section>

      {!report && (
        <div className="mdr-status" role="status">
          <p>{workspace.qualityStatus === 'STALE' ? '快照已过期，更新数据后再核对研判。' : error ? '研判暂时无法读取，当前显示规则速读。' : ['QUEUED', 'RUNNING'].includes(reading?.status ?? '') ? '正在对比近期市场数据，完成后会自动显示。' : reading?.status === 'DISABLED' ? '市场 AI 已关闭，继续使用规则速读与原始图表。' : reading?.status === 'UNAVAILABLE' ? 'AI 配置或当日市场数据不足，可先查看已保存的市场事实。' : reading?.message ?? '可生成一份当日市场研判，完成后会保存供重复查看。'}</p>
          {workspace.qualityStatus === 'STALE' ? null : error ? <button type="button" onClick={reload}>重新读取研判</button>
            : ['NOT_GENERATED', 'FAILED'].includes(reading?.status ?? '') ? <button type="button" disabled={sending} onClick={() => void generate()}>{sending ? '正在提交…' : reading?.status === 'FAILED' ? '重试研判' : '生成当日研判'}</button> : null}
        </div>
      )}

      {report && (
        <>
          <section className="mdr-change">
            <div className="mdr-change-tag">
              <span className="mdr-eyebrow">DELTA // 相比前期</span>
            </div>
            <div className="mdr-change-body">
              <h3>{report.change.title}</h3>
              <p>{report.change.detail}</p>
              {evidence(report.change.factIds)}
            </div>
          </section>

          <div className="mdr-two-column">
            <section className="mdr-section is-support">
              <header>
                <span className="mdr-signal mdr-support" />
                <h3>支撑当前判断的变化</h3>
                <span>SUPPORTING</span>
              </header>
              <div className="mdr-point-list">{report.drivers.map((item, i) => point(item, i, 'S'))}</div>
            </section>
            <section className="mdr-section is-caution">
              <header>
                <span className="mdr-signal mdr-caution" />
                <h3>还没有对齐的信号</h3>
                <span>DIVERGENCE</span>
              </header>
              <div className="mdr-point-list">{report.contradictions.map((item, i) => point(item, i, 'D'))}</div>
            </section>
          </div>

          <section className="mdr-section mdr-sectors">
            <header>
              <h3>接下来，先研究哪些行业</h3>
              <span>按本次研判的观察顺序</span>
            </header>
            {report.sectors.length ? (
              <div className="mdr-sector-grid">
                {report.sectors.map((sector, index) => (
                  <article className="mdr-sector-card" key={sector.sectorCode}>
                    <div className="mdr-sector-title">
                      <span>PRIORITY {String(index + 1).padStart(2, '0')}</span>
                      <h4>{reading?.sectorNames[sector.sectorCode] ?? sector.sectorCode}</h4>
                    </div>
                    {onOpenSector && <button type="button" onClick={() => onOpenSector(sector.sectorCode)}>核对行业行情 ↗</button>}
                    <p>{sector.reason}</p>
                    <div className="mdr-watch-box">
                      <p className="mdr-watch"><strong>继续观察</strong>{sector.watchCondition}</p>
                      {evidence(sector.factIds)}
                    </div>
                  </article>
                ))}
              </div>
            ) : <p className="mdr-empty-note">当前没有足够依据形成行业观察顺序。</p>}
          </section>

          <section className="mdr-section mdr-conditions">
            <header>
              <h3>什么变化，会改变今天的判断</h3>
              <span>留给后续交易日验证</span>
            </header>
            <div className="mdr-tripwire-grid">
              {report.conditions.map((item, i) => point(item, i, 'TW'))}
            </div>
          </section>
        </>
      )}

      <details className="mdr-rule-reference">
        <summary>查看规则复盘参考</summary>
        <p>{workspace.dailyReview?.headline ?? workspace.regime?.explanation}</p>
        <p>{workspace.dailyReview?.indexOverview}</p>
        <p>{workspace.dailyReview?.breadthConclusion}</p>
      </details>
    </div>
  );
}
