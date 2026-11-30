import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { AllocationReadout, chooseFamily, defaultRecipe, type Selection } from './ClassicStrategies';

describe('模拟账户模型决策', () => {
  const at = '2026-11-27T14:45:00+08:00';
  const selection: Selection = { at, knownAt:at, base:['600001'], candidates:['600001'], targets:{'600001':.2},
    ai:{stance:'ALLOCATE', model:'test', reason:'600001 留出部分现金', answeredAt:at, ceilings:{'600001':.4},
      items:[{code:'600001', percentOfCeiling:50, reason:'观察风险'}],
      evidence:{cash:10000, equity:10000, candidates:{'600001':{price:10,score:1,dailyMomentum:.04,annualVol:.2}}}} };

  it('separates the rule ceiling and model target and resolves names in model prose', () => {
    render(<AllocationReadout selection={selection} name={()=>'观察股票甲'}/>);
    expect(screen.getByText('观察股票甲 留出部分现金')).toBeInTheDocument();
    const targets = within(screen.getByRole('table', {name:'AI 仓位分配'}));
    expect(targets.getByText('40.00%')).toBeInTheDocument();
    expect(targets.getByText('20.00%')).toBeInTheDocument();
  });

  it('preserves the universe when selecting a research strategy and uses completed days', () => {
    const recipe = chooseFamily({...defaultRecipe, base:'SH_MAIN'}, 'AI_DEFENSIVE');
    expect(recipe).toMatchObject({base:'SH_MAIN', period:'1d', allocation:'MIN_VARIANCE', window:10});
  });
});
