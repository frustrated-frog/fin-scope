import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { InvestmentSignals } from './InvestmentSignals';

it('shows measured calibration before the first live signal and switches the estimate basis', async () => {
  const base = {clock:'10:15',group:2,horizon:3,delay:0,days:21,positiveDays:8,
    observations:40,eligible:100,gross:.02,excess:-.01,blocks:7,positiveBlocks:3};
  render(<InvestmentSignals study={{through:'2026-11-27',minDays:8,rows:[base,{...base,clock:'14:45',gross:.03}]}}
    entries={[]} name={c=>c}/>);
  expect(screen.getByText('-1.00%')).toBeInTheDocument();
  expect(screen.getByText(/可核验观察 40 \/ 100/)).toBeInTheDocument();
  await userEvent.selectOptions(screen.getByLabelText('收益口径'),'gross');
  await userEvent.selectOptions(screen.getByLabelText('观察时点'),'14:45');
  expect(screen.getByText('+3.00%')).toBeInTheDocument();
  expect(screen.queryByText('AI 与纯规则对照')).toBeNull();
});

it('switches the stock journal and keeps actual fills separate from watch entries', async () => {
  const at='2026-11-30T10:15:00+08:00';
  const entries = [{at,since:at,code:'甲',stage:'ENTER',shares:200,quantity:200,price:10,fee:5,reason:'成交'},
    {at,since:at,code:'乙',stage:'OBSERVE',shares:0,reason:'成本过高'}];
  render(<InvestmentSignals study={{}} entries={entries} name={c=>c}/>);
  const panel=within(screen.getByRole('region',{name:'逐股观察记录'}));
  expect(panel.getByText(/200 股 ×/)).toBeInTheDocument();
  await userEvent.selectOptions(panel.getByLabelText('查看股票'),'乙');
  expect(panel.getByText('成本过高')).toBeInTheDocument();
  expect(panel.queryByText(/200 股 ×/)).toBeNull();
});
