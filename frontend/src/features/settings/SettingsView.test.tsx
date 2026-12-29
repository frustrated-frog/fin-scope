import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, test, vi } from 'vitest';

import { api } from '../../shared/api/client';
import { SettingsView } from './SettingsView';

vi.mock('../../shared/api/client', () => ({ api: vi.fn() }));

beforeEach(() => {
  window.localStorage.clear();
  vi.mocked(api).mockReset();
  vi.mocked(api).mockImplementation((path) => {
    if (path === '/api/exports') {
      return Promise.resolve({ path: 'data/exports/finscope-2026-12-29.zip' });
    }
    return Promise.resolve({ status: 'ok' });
  });
});

test('probes backend health, exports backup archive, and persists default view preference', async () => {
  const user = userEvent.setup();
  const setMessage = vi.fn();
  const onToggleTheme = vi.fn();

  render(<SettingsView setMessage={setMessage} theme="dark" onToggleTheme={onToggleTheme} />);

  expect(await screen.findByText('Spring Boot 后端连接正常')).toBeInTheDocument();

  await user.click(screen.getByRole('button', { name: '生成备份包' }));
  await waitFor(() => expect(api).toHaveBeenCalledWith('/api/exports', { method: 'POST' }));
  expect(setMessage).toHaveBeenCalledWith('导出完成：data/exports/finscope-2026-12-29.zip');
  expect(await screen.findByText('data/exports/finscope-2026-12-29.zip')).toBeInTheDocument();

  const select = screen.getByLabelText('默认启动首页');
  await user.selectOptions(select, 'globalMarkets');
  expect(window.localStorage.getItem('finscope.defaultView')).toBe('globalMarkets');

  await user.click(screen.getByRole('button', { name: '切换至浅色' }));
  expect(onToggleTheme).toHaveBeenCalledTimes(1);
});
