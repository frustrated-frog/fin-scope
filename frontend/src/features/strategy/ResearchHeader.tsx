import type { ReactNode } from 'react';
import './ResearchWorkspace.css';

type Section = 'catalog' | 'experiments' | 'paper';

const sections = {
  catalog: { title: '策略与因子', metric: '盘中规则版本' },
  experiments: { title: '回测实验', metric: '实验记录' },
  paper: { title: '模拟执行', metric: '运行中账户' },
};

export function ResearchHeader({ section, count, children }: { section: Section; count?: number; children?: ReactNode }) {
  const { title, metric } = sections[section];
  return <header className="research-mast">
    <h3>{title}</h3>
    <span className="research-counter">{metric}<b>{count ?? '—'}</b></span>
    {children && <div className="research-header-actions">{children}</div>}
  </header>;
}
