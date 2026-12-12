import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { OvernightMatrix } from './OvernightMatrix';
import type { OvernightReport } from './overnightTypes';

const automatic = { cohort: 'AUTOMATIC', status: 'AVAILABLE', reason: '' };
const direction = { protocol: '', target: 'NEXT_SESSION_CLOSE_VS_DECISION_PRICE', upProbability: .6, status: 'AVAILABLE', reason: '' };
const row: OvernightReport = {
  id: 'a', mode: 'TAIL_ENTRY', instrumentCode: '000001.SZ', signalDate: '2026-12-10', cutoff: '14:45',
  generatedAt: '', status: 'WATCH', dataThrough: '', targetDate: '2026-12-11', costBps: 20, evidenceKind: 'FORWARD',
  inputFingerprint: '', modelVersion: '', targets: [], warnings: [], jointResearch: automatic, closeDirection: direction,
  outcome: { status: 'SETTLED', targets: [{ target: 'OPEN', actualNetReturn: -.03 }, { target: 'CLOSE', actualNetReturn: .02 }] },
};
const partial: OvernightReport = {
  ...row, id: 'b', instrumentCode: '600000.SH', closeDirection: { ...direction, upProbability: .4, referencePrice: 11 },
  outcome: { status: 'PARTIAL', targets: [{ target: 'OPEN', actualNetReturn: .01 }] },
};

test('keeps selections and chart in sync while sorting or switching settled windows', async () => {
  const user = userEvent.setup();
  const onOpen = vi.fn();
  const early = { ...row, id: 'c', cutoff: '14:30' };
  render(<OvernightMatrix mode="TAIL_ENTRY" records={[early, row, partial]} names={new Map()} onOpen={onOpen} />);
  const table = within(screen.getByRole('table'));
  expect(screen.getByRole('img')).toHaveAccessibleName(/开盘 -3.00%，同批均值 -1.00%.*收盘 \+2.00%，同批均值 \+2.00%/);
  expect(screen.getByText(/各时点样本 2 \/ 0 \/ 0 \/ 1/)).toBeVisible();
  await user.click(table.getByRole('button', { name: '600000.SH' }));
  expect(screen.getByRole('img')).toHaveAccessibleName(/开盘 \+1.00%.*收盘 —/);
  expect(screen.getByText('¥11.00')).toBeVisible();
  await user.click(table.getByRole('button', { name: '开盘' }));
  expect(table.getAllByRole('row')[1]).toHaveTextContent('600000.SH');
  await user.click(table.getByRole('button', { name: /开盘/ }));
  expect(table.getAllByRole('row')[1]).toHaveTextContent('000001.SZ');
  await user.click(screen.getByRole('button', { name: /完整研判/ }));
  expect(onOpen).toHaveBeenLastCalledWith(partial);
  await user.click(within(screen.getByRole('group', { name: '档案窗口' })).getByRole('button', { name: '14:30' }));
  expect(table.queryByRole('button', { name: '600000.SH' })).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: /完整研判/ }));
  expect(onOpen).toHaveBeenLastCalledWith(early);
});

test('isolates the most recent settled automatic cohort and excludes incompatible costs, dates and duplicate stocks', () => {
  const excluded: OvernightReport[] = [
    { ...partial, outcome: { status: 'PENDING', targets: [] }, signalDate: '2026-12-11' },
    { ...partial, jointResearch: { ...automatic, cohort: 'QUANT_POOL' } },
    { ...partial, jointResearch: undefined }, { ...partial, mode: 'AFTER_CLOSE_HOLDING' },
    { ...partial, targetDate: '2026-12-14' }, { ...partial, signalDate: '2026-12-09' },
    { ...partial, evidenceKind: 'RETROSPECTIVE' }, { ...partial, costBps: 10 },
  ];
  render(<OvernightMatrix mode="TAIL_ENTRY" records={[row, row, ...excluded]} names={new Map()} onOpen={vi.fn()} />);
  expect(screen.getByText(/自动扫描 · 1 只 · 成本 20 bp/)).toBeVisible();
  expect(screen.getByRole('img')).toHaveAccessibleName(/同批均值 -3.00%/);
});

test('keeps a historical prior and an old closing price target out of the model probabilities', () => {
  const records = [{ ...row, closeDirection: { ...direction, selectedModel: 'PRIOR' } },
    { ...partial, closeDirection: { ...direction, target: 'NEXT_SESSION_CLOSE_VS_SIGNAL_CLOSE' } }];
  render(<OvernightMatrix mode="TAIL_ENTRY" records={records} names={new Map()} onOpen={vi.fn()} />);
  expect(screen.queryByText('60.0%')).not.toBeInTheDocument();
  expect(screen.getAllByTitle(/历史上涨比例不参与排序/)).toHaveLength(2);
});

test('does not turn a missing entry price or a retrospective calculation into a settled group', () => {
  render(<OvernightMatrix mode="TAIL_ENTRY" records={[{ ...row, evidenceKind: 'RETROSPECTIVE' },
    { ...row, outcome: { status: 'ENTRY_UNVERIFIED', targets: [] } }]} names={new Map()} onOpen={vi.fn()} />);
  expect(screen.queryByRole('table')).not.toBeInTheDocument();
});
