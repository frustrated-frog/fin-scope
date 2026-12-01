import { useEffect, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import { api } from '../../shared/api/client';
import { Panel, Table } from './DeskStudy';
import { TerminalSeries } from './TerminalSeries';

type Group = { mean: number | null; days: number; n: number };
export interface HorizonStudy {
  comparisons: Record<string, Record<string, Group[]>>;
  timeline: {
    day: string;
    groups: (number | null)[];
    spread: number | null;
    ic: number | null;
    rankIc: number | null;
    pairedStocks: number;
    nav: (number | null)[];
    turnover: (number | null)[];
  }[];
  decay: {
    horizon: number;
    ic: number | null;
    rankIc: number | null;
    spread: number | null;
    icDays: number;
    rankIcDays: number;
    spreadDays: number;
  }[];
}
const pct = (n: number | null | undefined) => (n == null ? '—' : (100 * n).toFixed(2) + '%');
export function HorizonComparison({
  study,
  horizon,
  ranking,
}: {
  study: HorizonStudy;
  horizon: number;
  ranking: string;
}) {
  const paired = study.decay?.find((row) => row.horizon === horizon);
  const last = study.timeline.map((p) => p.spread != null).lastIndexOf(true);
  const [index, pick] = useState(Math.max(0, last));
  return (
    <div className="fr-grid">
      <Panel title="不同持有期的条件超额收益" aside={<small>每个信号日起算</small>}>
        <Table
          columns={['排名范围', '持有期', '低值组', '中间组', '高值组', '有效样本数']}
          rows={Object.entries(study.comparisons).flatMap(([mode, horizons]) =>
            Object.entries(horizons).map(([days, groups]) => [
              mode === 'POOL' ? '全池' : '行业内',
              days + ' 日',
              ...groups.map((g) => pct(g.mean)),
              groups.reduce((n, g) => n + g.n, 0).toLocaleString(),
            ]),
          )}
        />
        <p className="ds-note">
          行业内排名要求同一行业至少有三只有效股票且因子有差异。多日窗口可重叠，样本数按股票和信号日计。
        </p>
      </Panel>
      <Panel
        title="高低组收益差"
        aside={
          <small>
            {ranking === 'POOL' ? '全池' : '行业内'} · {horizon} 个交易日
          </small>
        }
      >
        <TerminalSeries
          labels={study.timeline.map((p) => p.day)}
          selected={index}
          onPick={pick}
          format={pct}
          title="按信号日查看"
          baseline={0}
          height={146}
          lines={[{ name: '高值组 − 低值组', color: '#51cbca', values: study.timeline.map((p) => p.spread) }]}
        />
        {paired && (
          <footer className="fr-foot">
            <small>
              同期平均高低差 <b>{pct(paired.spread)}</b>
            </small>
            <small>{paired.spreadDays} 个配对日</small>
          </footer>
        )}
      </Panel>
    </div>
  );
}

export function ResearchExplanation({
  id,
  view,
  refresh,
}: {
  id: string;
  view: string;
  refresh: () => void;
}) {
  const [answer, setAnswer] = useState<{ text: string; model: string }>();
  const [error, fail] = useState(''),
    [busy, loading] = useState(false);
  const current = useRef<AbortController>();
  useEffect(() => () => current.current?.abort(), []);
  async function explain() {
    const ctrl = new AbortController();
    current.current = ctrl;
    loading(true);
    fail('');
    try {
      const reply = await api<{ text: string; model: string }>(
        `/api/quant/financial-research/${id}/explanations/${view}`,
        { method: 'POST', signal: ctrl.signal },
      );
      if (!ctrl.signal.aborted) {
        setAnswer(reply);
      }
    } catch (e) {
      if (!ctrl.signal.aborted) {
        fail(e instanceof Error ? e.message : '讲解暂时不可用');
      }
    } finally {
      if (!ctrl.signal.aborted) {
        loading(false);
      }
    }
  }
  return (
    <Panel
      title="AI 研究讲解"
      aside={
        answer ? (
          <small>{answer.model}</small>
        ) : (
          <button type="button" disabled={busy} onClick={explain}>
            {busy ? '正在生成…' : '解读本次结果'}
          </button>
        )
      }
    >
      {answer && (
        <div className="fr-explanation">
          <ReactMarkdown>{answer.text}</ReactMarkdown>
        </div>
      )}
      {error && (
        <p className="ds-note" role="alert">
          {error} <button onClick={refresh}>重新计算样本</button>
        </p>
      )}
    </Panel>
  );
}
