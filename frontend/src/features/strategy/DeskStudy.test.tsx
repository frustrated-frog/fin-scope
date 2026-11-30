import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { api } from '../../shared/api/client';
import { DeskStudy } from './DeskStudy';
import { StudyClassroom } from './InvestmentDesk';
import type { PaperVersion } from './PaperLab';

vi.mock('../../shared/api/client', () => ({ api: vi.fn() }));

const versions = [17, 18].map((id) => ({ id, spec: { rule: { name: '策略 ' + id } } })) as PaperVersion[];
const snapshot = (name: string) => ({
  mode: 'market',
  first: '2026-11-02',
  last: '2026-11-27',
  stockNames: { member: name },
  result: {
    day: '2026-11-27',
    days: ['2026-11-27'],
    knownAt: '2026-11-27T09:35',
    rows: [{ code: 'member', close: 15, change: 0.02, volume: 10200 }],
  },
});

afterEach(() => {
  vi.resetAllMocks();
  window.history.replaceState(null, '', '/');
});

it('keeps the selected strategy and stock names when an older market response arrives late', async () => {
  let resolveOld: (data: unknown) => void = () => {};
  vi.mocked(api)
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveOld = resolve;
        })
    )
    .mockResolvedValueOnce(snapshot('新成分'));
  render(<DeskStudy mode="market" versions={versions} />);
  await userEvent.selectOptions(screen.getByLabelText('策略版本'), '18');
  expect((await screen.findAllByText('新成分')).length).toBeGreaterThan(0);
  await act(async () => resolveOld(snapshot('旧成分')));
  expect(screen.queryByText('旧成分')).toBeNull();
  expect(new URL(window.location.href).searchParams.get('deskVersion')).toBe('18');
});

it('restores the selected classroom case and uses its version rather than the default', async () => {
  window.history.replaceState(null, '', '/?quantTab=classroom&deskLesson=market&deskVersion=18');
  vi.mocked(api).mockResolvedValue(snapshot('当日成分'));
  render(<StudyClassroom versions={versions} />);
  await screen.findByRole('heading', { name: '当日涨跌分布' });
  expect(screen.getByRole('button', { name: '历史市场切片' })).toHaveAttribute('aria-pressed', 'true');
  expect(JSON.parse(String(vi.mocked(api).mock.calls[0][1]?.body))).toMatchObject({ mode: 'market', version: 18 });
});
