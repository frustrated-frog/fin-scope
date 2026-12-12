import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, test, vi } from 'vitest';
import { api } from '../../shared/api/client';
import { LiveNewsPanel } from './LiveNewsPanel';
import type { NewsPage, NewsReport } from './newsWindowTypes';

vi.mock('../../shared/api/client', () => ({ api: vi.fn() }));
let onRevision: () => void;
vi.mock('../../shared/api/useViewRevision', () => ({
  useViewRevision: (_: unknown, callback: () => void) => {
    onRevision = callback;
  },
}));
const report: NewsReport = {
  id: 'CLS:1',
  title: '开普检测中标334万元合同',
  content: '公司公告中标设备采购项目。',
  providerCode: 'CLS',
  sourceName: '财联社',
  kind: 'FLASH',
  publishedAt: '2026-09-20T15:34:00',
  firstSeenAt: '2026-09-21T08:00:00',
  lastSeenAt: '2026-09-21T08:00:00',
  contentVersion: 2,
  readVersion: 1,
  unread: true,
  historicalBackfill: true,
  manuallyReviewed: false,
};
const page: NewsPage = {
  items: [report],
  total: 251,
  asOfSequence: 251,
  asOfTime: '2026-09-21T08:00:00',
  page: 0,
  size: 50,
  sources: ['财联社'],
  categoryCounts: { ALL: 251 },
};
let latest = page;
beforeEach(() => {
  latest = page;
  vi.mocked(api).mockReset();
  vi.mocked(api).mockImplementation(async (path) => {
    if (path === '/api/news/window/filters') {
      return [];
    }
    if (path === '/api/news/categories') {
      return [{ code: 'COMPANY', name: '公司动态' }];
    }
    if (path.startsWith('/api/news/window?')) {
      return latest;
    }
    if (path.startsWith('/api/news/window/detail')) {
      return {
        report,
        reactions: [],
        versions: [
          {
            reportId: report.id,
            version: 2,
            title: report.title,
            content: report.content,
            detectedAt: report.lastSeenAt,
          },
          {
            reportId: report.id,
            version: 1,
            title: report.title,
            content: '金额待披露',
            detectedAt: report.firstSeenAt,
          },
        ],
      };
    }
    return true;
  });
});
function setup() {
  return render(<LiveNewsPanel setMessage={vi.fn()} addToast={vi.fn()} />);
}

test('queries the server beyond the rendered page and keeps the pagination watermark', async () => {
  setup();
  await screen.findByText('共 251 条 · 第 1 / 6 页');
  fireEvent.click(screen.getByRole('button', { name: '下一页' }));
  await waitFor(() =>
    expect(api).toHaveBeenCalledWith(expect.stringMatching(/page=1.*asOfSequence=251.*asOfTime=2026/)),
  );
  fireEvent.change(screen.getByRole('searchbox'), {
    target: { value: '芯片' },
  });
  fireEvent.click(screen.getByRole('button', { name: '检索' }));
  await waitFor(() =>
    expect(api).toHaveBeenCalledWith(expect.stringMatching(/query=%E8%8A%AF%E7%89%87.*page=0.*asOfSequence=0/)),
  );
});

test('opens on publication time, shows coverage and switches to priority order', async () => {
  latest = { ...page, items: [{ ...report, coverageSources: 3, eventPriority: 87, coverageBonus: 22 }] };
  setup();
  expect(await screen.findByText('3 家媒体报道')).toBeVisible();
  expect(screen.getByText('优先级 87')).toBeVisible();
  expect(api).toHaveBeenCalledWith(expect.stringContaining('priorityOrder=false'));
  fireEvent.change(screen.getByLabelText('资讯排序'), { target: { value: 'priority' } });
  await waitFor(() => expect(api).toHaveBeenCalledWith(expect.stringContaining('priorityOrder=true')));
  expect(screen.getByRole('complementary', { name: '最新动态' })).toBeVisible();
  fireEvent.change(screen.getByLabelText('资讯排序'), { target: { value: 'time' } });
  await waitFor(() => expect(api).toHaveBeenCalledWith(expect.stringContaining('priorityOrder=false')));
});

test('defers background changes until the reader accepts them', async () => {
  setup();
  await screen.findByRole('heading', { name: report.title });
  latest = { ...page, items: [{ ...report, id: 'CLS:2', title: '新公告' }] };
  await act(async () => {
    onRevision();
  });
  expect(screen.getByRole('heading', { name: report.title })).toBeInTheDocument();
  expect(screen.queryByText('新公告')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '有新报道或内容更新，点击查看' }));
  expect(await screen.findByRole('heading', { name: '新公告' })).toBeInTheDocument();
});

test('reads the displayed version, shows source revisions and does not invent stock associations', async () => {
  setup();
  fireEvent.click(await screen.findByRole('button', { name: /阅读资讯：开普检测中标/ }));
  await waitFor(() =>
    expect(api).toHaveBeenCalledWith('/api/news/window/read?id=CLS%3A1&version=2', { method: 'POST' }),
  );
  fireEvent.click(screen.getByRole('button', { name: /内容变化/ }));
  expect((await screen.findAllByText('金额待披露')).length).toBeGreaterThan(0);
  fireEvent.click(screen.getByRole('button', { name: '股票反应' }));
  expect(screen.getByText(/尚未建立可靠的股票关联/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '关闭新闻详情' }));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});

test('failed detail retrieval does not mark the report read', async () => {
  const original = vi.mocked(api).getMockImplementation()!;
  vi.mocked(api).mockImplementation((path) =>
    path.startsWith('/api/news/window/detail') ? Promise.reject(new Error('详情暂不可用')) : original(path),
  );
  setup();
  fireEvent.click(await screen.findByRole('button', { name: /阅读资讯：开普检测中标/ }));
  expect(await screen.findByRole('alert')).toHaveTextContent('详情暂不可用');
  expect(vi.mocked(api).mock.calls.some(([path]) => path.startsWith('/api/news/window/read'))).toBe(false);
});

test('only generates a selected news version after the reader clicks and reuses its result', async () => {
  const original = vi.mocked(api).getMockImplementation()!;
  const path = '/api/news/window/interpretation?id=CLS%3A1&version=2';
  const post = vi.fn();
  const result = {
    formatVersion: 4, facts: ['公司披露中标设备采购项目'], whyItMatters: '采购进度决定供应商何时需要先行垫资。',
    reading: { lead: '公司披露中标设备采购项目', concepts: [{ term: '中标', meaning: '采购方选定了供应商。' }],
      sections: [{ question: '现在就能确认收入吗？', answer: '通常还要履约，收到订单和确认收入的时间可以不同。' },
        { question: '框架协议有什么区别？', answer: '具体采购量可能由后续订单确定。' }] },
    unknowns: ['签署时间'], nextChecks: ['正式合同公告'],
  };
  vi.mocked(api).mockImplementation((url, options) => {
    if (url === path) {
      if (options?.method === 'POST') {
        post();
      }
      return Promise.resolve({ contentVersion: 2, available: true, current: post.mock.calls.length
        ? { contentVersion: 2, status: 'SUCCESS', result } : null });
    }
    return original(url, options);
  });
  setup();
  fireEvent.click(await screen.findByRole('button', { name: /阅读资讯：开普检测中标/ }));
  const generate = await screen.findByRole('button', { name: '生成 AI 解读' });
  expect(screen.getByRole('dialog', { name: report.title })).toHaveClass('radar-detail-drawer', 'dossier-window');
  expect(screen.getByRole('button', { name: 'AI 解读' })).toHaveAttribute('aria-pressed', 'true');
  await waitFor(() => expect(generate).toBeEnabled());
  expect(post).not.toHaveBeenCalled();
  fireEvent.click(generate);
  expect(await screen.findByText(result.reading.sections[0].answer, { exact: false })).toBeVisible();
  expect(screen.getByText(result.reading.lead)).toBeVisible();
  const article = screen.getByText(result.reading.lead).closest('.radar-interpretation-grid')!;
  expect(article.querySelector('details')).toBeNull();
  expect(article).toHaveTextContent('中标：采购方选定了供应商。');
  expect(article.querySelector('.radar-dossier-impact')).toHaveTextContent(result.whyItMatters);
  expect(article).toHaveTextContent(result.reading.sections[1].question);
  expect(article).toHaveTextContent(result.reading.sections[1].answer);
  expect(screen.queryByRole('heading', { name: '待确认事项' })).not.toBeInTheDocument();
  expect(post).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole('button', { name: '关闭新闻详情' }));
  fireEvent.click(screen.getByRole('button', { name: /阅读资讯：开普检测中标/ }));
  fireEvent.click(await screen.findByRole('button', { name: '查看 AI 解读' }));
  expect(await screen.findByText(result.reading.sections[0].answer, { exact: false })).toBeVisible();
  expect(post).toHaveBeenCalledTimes(1);
});

test('allows manual classification of an unclassified report and keeps content after a failure', async () => {
  const original = vi.mocked(api).getMockImplementation()!;
  vi.mocked(api).mockImplementation((path) =>
    path.startsWith('/api/news/window/review') ? Promise.reject(new Error('保存暂不可用')) : original(path),
  );
  const toast = vi.fn();
  render(<LiveNewsPanel setMessage={vi.fn()} addToast={toast} />);
  fireEvent.click(await screen.findByRole('button', { name: /阅读资讯：开普检测中标/ }));
  fireEvent.click(await screen.findByRole('button', { name: '新闻原文' }));
  await screen.findByText('分类依据');
  fireEvent.change(screen.getByLabelText('调整分类'), {
    target: { value: 'COMPANY' },
  });
  fireEvent.click(screen.getByRole('button', { name: '保存分类' }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith('保存暂不可用', 'error'));
  expect(screen.getByRole('dialog')).toHaveTextContent(report.content);
});

test('saves reusable filters with current applied conditions', async () => {
  setup();
  await screen.findByRole('heading', { name: report.title });
  fireEvent.click(screen.getByText('保存当前筛选'));
  fireEvent.change(screen.getByLabelText('筛选名称'), {
    target: { value: '合同跟踪' },
  });
  const original = vi.mocked(api).getMockImplementation()!;
  vi.mocked(api).mockImplementation((path, options) =>
    options?.method === 'POST' && path.endsWith('/filters')
      ? Promise.resolve({ id: 'f1', name: '合同跟踪', query: {} })
      : original(path, options),
  );
  fireEvent.click(screen.getByRole('button', { name: '保存' }));
  expect(await screen.findByRole('button', { name: '合同跟踪' })).toBeInTheDocument();
});


test('groups event reports by default and can show all originals', async () => {
  latest = { ...page, items: [{ ...report, mergedReportCount: 3 }] };
  setup();
  expect(await screen.findByText('合并 3 条报道')).toBeInTheDocument();
  const toggle = screen.getByRole('checkbox', { name: '合并同事件报道' });
  expect(toggle).toBeChecked();
  fireEvent.click(toggle);
  await waitFor(() => expect(api).toHaveBeenCalledWith(expect.stringMatching(/groupEvents=false/)));
});

test('page two compares incoming headlines with the original first page and keeps the reading position', async () => {
  const second = { ...page, page: 1, items: [{ ...report, id: 'CLS:0', title: '第二页原稿' }] };
  const sourceHealth = [{ providerCode: 'THS_NEWS_FLASH', status: 'HEALTHY', latestPublishedAt: '2026-09-21T05:30:00',
    lastSuccessAt: page.asOfTime, publicationAgeMinutes: 150 }];
  const original = vi.mocked(api).getMockImplementation()!;
  vi.mocked(api).mockImplementation(async path => path.includes('page=1&') ? second : original(path));
  setup();
  await screen.findByRole('heading', { name: report.title });
  fireEvent.click(screen.getByRole('button', { name: '下一页' }));
  await screen.findByRole('heading', { name: '第二页原稿' });
  latest = { ...page, sourceHealth };
  await act(async () => onRevision());
  expect(screen.queryByText(/有新报道或内容更新/)).toBeNull();
  expect(screen.getByText(/近 1 小时无新稿/)).toBeVisible();
  expect(screen.getByText('2026-09-21 05:30')).toBeInTheDocument();
  latest = { ...page, items: [{ ...report, contentVersion: 3 }] };
  await act(async () => onRevision());
  expect(screen.getByRole('heading', { name: '第二页原稿' })).toBeVisible();
  expect(screen.getByRole('button', { name: /有新报道或内容更新/ })).toBeVisible();
});

test('expired and reordered stories alone do not trigger an update but a new arrival does', async () => {
  setup();
  await screen.findByRole('heading', { name: report.title });
  latest = { ...page, total: 250, items: [{ ...report, id: 'old', arrivalSequence: 123 }] };
  await act(async () => onRevision());
  expect(screen.queryByText(/有新报道或内容更新/)).toBeNull();
  latest = { ...page, items: [{ ...report, id: 'new', arrivalSequence: 252 }] };
  await act(async () => onRevision());
  expect(screen.getByRole('button', { name: /有新报道或内容更新/ })).toBeVisible();
});

test('compares raw headlines and grouped highlights independently on refresh', async () => {
  const group = { ...report, mergedReportCount: 3, arrivalSequence: 100 };
  latest = { ...page, highlights: [group] };
  setup();
  await screen.findByRole('heading', { name: report.title });
  fireEvent.click(screen.getByRole('checkbox', { name: '合并同事件报道' }));
  await screen.findByRole('heading', { name: report.title });
  await act(async () => onRevision());
  expect(screen.queryByText(/有新报道或内容更新/)).toBeNull();
  latest = { ...latest, highlights: [{ ...group, mergedReportCount: 4 }] };
  await act(async () => onRevision());
  expect(screen.getByRole('button', { name: /有新报道或内容更新/ })).toBeVisible();
});

test('uses the wire and full-window highlights by default and switches to the announcement channel', async () => {
  latest = { ...page, highlights: [{ ...report, id: 'A', title: '窗口重点', eventPriority: 85 }],
    channelCounts: { WIRE: 251, ALL: 275, ANNOUNCEMENTS: 26 } };
  setup();
  expect(await screen.findByText('窗口重点')).toBeVisible();
  expect(api).toHaveBeenCalledWith(expect.stringMatching(/channel=WIRE.*includeHighlights=true/));
  fireEvent.click(screen.getByRole('button', { name: '公司公告' }));
  await waitFor(() => expect(api).toHaveBeenCalledWith(expect.stringMatching(/channel=ANNOUNCEMENTS.*page=0/)));
  expect(screen.getByRole('button', { name: '公司公告' })).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(screen.getByText('重置'));
  expect(screen.getByRole('button', { name: '资讯流' })).toHaveAttribute('aria-pressed', 'true');
});

test('clears an incompatible flash filter on entry to announcements and keeps the search', async () => {
  setup();
  await screen.findByRole('heading', { name: report.title });
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'test' } });
  fireEvent.change(screen.getByLabelText('报道类型'), { target: { value: 'FLASH' } });
  await screen.findByRole('heading', { name: report.title });
  fireEvent.click(screen.getByRole('button', { name: '公司公告' }));
  await screen.findByRole('heading', { name: report.title });
  expect(api).toHaveBeenCalledWith(expect.stringMatching(/query=test.*kind=ALL.*channel=ANNOUNCEMENTS/));
  expect(screen.getByText('实时快讯')).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: '资讯流' }));
  await screen.findByRole('heading', { name: report.title });
  expect(screen.getByText('实时快讯')).toBeEnabled();
});

test('displays each grouped source and opens the correct original rather than the representative', async () => {
  const copy = { ...report, id: 'THS:2', sourceName: '同花顺', title: '同一事件的另一篇稿件' };
  latest = { ...page, items: [{ ...report, mergedReportCount: 2, members: [report, copy] }] };
  setup();
  fireEvent.click(await screen.findByText('合并 2 条报道'));
  expect(screen.getByText(copy.title)).toBeVisible();
  expect(api).not.toHaveBeenCalledWith(expect.stringContaining('/detail?'));
  fireEvent.click(screen.getByText(copy.title));
  await waitFor(() => expect(api).toHaveBeenCalledWith('/api/news/window/detail?id=THS%3A2'));
});

test('opening a stock keyword includes announcements and retains that scope when changing order', async () => {
  render(<LiveNewsPanel initialSearch="开普检测" setMessage={vi.fn()} addToast={vi.fn()} />);
  await screen.findByText('共 251 条 · 第 1 / 6 页');
  expect(screen.getByRole('button', { name: '全部报道' })).toHaveAttribute('aria-pressed', 'true');
  fireEvent.change(screen.getByLabelText('资讯排序'), { target: { value: 'priority' } });
  expect(api).toHaveBeenCalledWith(expect.stringMatching(/priorityOrder=true.*channel=ALL/));
});
