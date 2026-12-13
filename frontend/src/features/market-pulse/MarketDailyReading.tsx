import { useMarketReading } from './useMarketReading';
import type { ReadingFact, ReadingPoint } from './useMarketReading';
import type { MarketPulseWorkspace } from './marketPulseTypes';
import './MarketPulseTerminal.css';

export type { MarketReading } from './useMarketReading';

function clamp(value: number, min: number, max: number) {
  return Math.max(min, Math.min(max, value));
}

function AdvanceArcGauge({ ratio }: { ratio?: number }) {
  const valid = ratio != null && Number.isFinite(ratio);
  const pct = valid ? clamp(ratio * 100, 0, 100) : 0;
  const tone = !valid ? 'neutral' : pct >= 50 ? 'up' : 'down';
  return (
    <div className={`mdr-gauge-arc is-${tone}`} aria-hidden="true">
      <svg viewBox="0 0 100 54">
        <path className="mdr-arc-track" d="M 10 50 A 40 40 0 0 1 90 50" />
        <line className="mdr-arc-mid" x1="50" y1="6" x2="50" y2="14" />
        {valid && <path className="mdr-arc-fill" d="M 10 50 A 40 40 0 0 1 90 50" pathLength="100" strokeDasharray={`${pct} 100`} />}
      </svg>
    </div>
  );
}

function MedianVectorMeter({ value }: { value?: number }) {
  const valid = value != null && Number.isFinite(value);
  const magnitude = valid ? clamp(Math.abs(value) / 3, 0, 1) * 50 : 0;
  const isUp = valid && value >= 0;
  return (
    <div className="mdr-vector-meter" aria-hidden="true">
      <span className="mdr-vector-zero" />
      {valid && (
        <span
          className={`mdr-vector-fill ${isUp ? 'is-up' : 'is-down'}`}
          style={isUp ? { left: '50%', width: `${magnitude}%` } : { right: '50%', width: `${magnitude}%` }}
        />
      )}
    </div>
  );
}

function LiquiditySegments({ amount }: { amount?: number }) {
  const trillion = amount != null && Number.isFinite(amount) ? amount / 1e12 : null;
  const lit = trillion == null ? 0 : Math.round(clamp((trillion - 0.4) / 2.2, 0.08, 1) * 12);
  return (
    <div className="mdr-liq-segments" aria-hidden="true">
      {Array.from({ length: 12 }, (_, idx) => (
        <i key={idx} className={idx < lit ? 'is-lit' : ''} />
      ))}
    </div>
  );
}

function TrendDepthBar({ ratio }: { ratio?: number }) {
  const valid = ratio != null && Number.isFinite(ratio);
  const pct = valid ? clamp(ratio * 100, 0, 100) : 0;
  return (
    <div className="mdr-depth-bar" aria-hidden="true">
      <span className="mdr-depth-mid" />
      {valid && <span className="mdr-depth-fill" style={{ width: `${pct}%` }} />}
    </div>
  );
}

export function MarketDailyReading({ workspace, dates, onLoad, onOpenPanorama, onOpenSector, onOpenBreadth, onRefresh, refreshing }: {
  workspace: MarketPulseWorkspace; dates: string[]; onLoad: (date: string) => void;
  onOpenSector?: (code: string) => void; onOpenPanorama: () => void; onOpenBreadth: () => void; onRefresh?: () => void; refreshing?: boolean;
}) {
  const date = workspace.businessDate ?? '';
  const { reading, error, sending, generate, reload } = useMarketReading(date, workspace.generatedAt);
  const report = reading?.status === 'READY' ? reading.report : undefined;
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

  const breadth = workspace.breadth;
  const advanceRatio = breadth?.advanceRatio;
  const medianChangePct = breadth?.medianChangePct;
  const totalAmount = breadth?.totalAmount;
  const ma20Ratio = breadth?.trendBreadth?.ma20Ratio;
  const ma20Count = breadth?.trendBreadth?.ma20ValidCount;

  return (
    <div className="mdr-workspace" aria-label="每日市场速读">
      <header className="mdr-header">
        <div className="mdr-header-title">
          <span className="mdr-eyebrow">CHANNEL 01 // DAILY INTELLIGENCE BRIEF</span>
          <h2>今天的市场，先看这里</h2>
          <p>先锁定整体状态与多空张力，再下钻全行业热力与微观宽度。</p>
        </div>
        <div className="mdr-header-actions">
          <label>
            交易日
            <select aria-label="速读交易日" value={date} onChange={event => onLoad(event.target.value)}>
              {[...new Set([date, ...dates])].filter(Boolean).map(item => <option key={item}>{item}</option>)}
            </select>
          </label>
          {onRefresh && (
            <button type="button" aria-label="立即补刷新" disabled={refreshing} onClick={onRefresh}>
              {refreshing ? '正在更新…' : '更新市场数据'}
            </button>
          )}
        </div>
      </header>

      <div className="mdr-hero-grid">
        <section className="mdr-thesis" aria-label={report ? 'AI市场研判' : '规则市场速读'}>
          <div className="mdr-thesis-meta">
            <span>{report ? report.stateLabel : '规则速读'}</span>
            <small>{date} · {report ? 'AI 综合研判' : '基于已保存市场快照'}</small>
          </div>
          <h3>{report?.headline ?? workspace.dailyReview?.headline ?? workspace.regime?.explanation ?? '等待当日市场快照'}</h3>
          <p>{report?.summary ?? workspace.dailyReview?.breadthConclusion ?? '可先展开全景与市场宽度，核对当天的事实。'}</p>
          <footer>
            <span>{report ? `数据截至 ${reading?.asOf?.replace('T', ' ').slice(0, 16) ?? date}` : reading?.status === 'DISABLED' ? '规则速读 · 可继续核对原始数据' : '规则结论会在研判完成后更新为 AI 速读'}</span>
            <div className="mdr-thesis-links">
              <button type="button" onClick={onOpenPanorama}>核对市场全景 <span aria-hidden="true">↗</span></button>
              <button type="button" onClick={onOpenBreadth}>查看市场宽度 <span aria-hidden="true">↗</span></button>
            </div>
          </footer>
        </section>

        <section className="mdr-telemetry-grid" aria-label="核心市场脉搏仪表">
          <article className="mdr-metric-tile">
            <header><span>上涨家数占比</span><small>BREADTH</small></header>
            <div className="mdr-metric-visual">
              <strong data-sign={advanceRatio == null ? undefined : advanceRatio >= 0.5 ? 1 : -1}>
                {advanceRatio == null ? '—' : `${(advanceRatio * 100).toFixed(1)}%`}
              </strong>
              <AdvanceArcGauge ratio={advanceRatio} />
            </div>
          </article>

          <article className="mdr-metric-tile">
            <header><span>涨跌中位数</span><small>MEDIAN Δ</small></header>
            <strong data-sign={medianChangePct == null ? undefined : Math.sign(medianChangePct) || undefined}>
              {medianChangePct == null ? '—' : `${medianChangePct > 0 ? '+' : ''}${medianChangePct.toFixed(2)}%`}
            </strong>
            <MedianVectorMeter value={medianChangePct} />
          </article>

          <article className="mdr-metric-tile">
            <header><span>全市场成交额</span><small>LIQUIDITY</small></header>
            <strong>{totalAmount == null ? '—' : `${(totalAmount / 1e12).toFixed(2)} 万亿`}</strong>
            <LiquiditySegments amount={totalAmount} />
          </article>

          <article className="mdr-metric-tile">
            <header>
              <span>{`MA20 上方占比${ma20Count != null ? `（${ma20Count}只样本）` : ''}`}</span>
              <small>TREND</small>
            </header>
            <strong>{ma20Ratio == null ? '—' : `${(ma20Ratio * 100).toFixed(1)}%`}</strong>
            <TrendDepthBar ratio={ma20Ratio} />
          </article>
        </section>
      </div>

      {!report && (
        <div className="mdr-status" role="status">
          <p>{error ? '研判暂时无法读取，当前显示规则速读。' : ['QUEUED', 'RUNNING'].includes(reading?.status ?? '') ? '正在对比近期市场数据，完成后会自动显示。' : reading?.status === 'DISABLED' ? '市场 AI 已关闭，继续使用规则速读与原始图表。' : reading?.status === 'UNAVAILABLE' ? 'AI 配置或当日市场数据不足，可先查看已保存的市场事实。' : reading?.message ?? '可生成一份当日市场研判，完成后会保存供重复查看。'}</p>
          {error ? <button type="button" onClick={reload}>重新读取研判</button>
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
        <p>{workspace.dailyReview?.breadthConclusion}</p>
      </details>
    </div>
  );
}
