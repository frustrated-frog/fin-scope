import { expect, test } from 'vitest';
import { factorDirectory } from './factorDirectory';
import type { PaperVersion } from './PaperLab';
import { defaultRecipe } from './ClassicStrategies';

function version(id:number, period:'15m'|'1d'): PaperVersion {
  return {id,spec:{pool:'COHORT',capital:10000,codes:[],source:'TEST',origin:'样本',rule:{
    kind:'python',name:'双均线',hypothesis:'均线距离',factor:'短长均线比值',code:'',snapshot:'hash',
    recipe:{...defaultRecipe,period}}}};
}

test('keeps similar names distinct across frequencies and only links published asset versions',()=>{
  const rows=factorDirectory([], [version(1,'15m'),version(2,'1d')],[
    {id:'a',name:'双均线距离',studies:2,uses:2,version:1,versions:[2],rankIC:0},
  ],[]);
  const same=rows.filter(r=>r.name==='双均线距离');
  expect(new Set(same.map(r=>r.key)).size).toBe(3);
  expect(same.find(r=>r.period==='15 分钟')?.versionIds).toEqual([1]);
  expect(same.find(r=>r.period==='日线')?.status).toBe('尚无独立检验');
  expect(same.find(r=>r.asset)?.versionIds).toEqual([2]);
  expect(same.find(r=>r.asset)?.status).toBe('1 日 Rank IC 0.000');
});

test('shows the exact features and weights stored in the published model',()=>{
  const v=version(3,'15m');
  v.modelFeatures=['尾盘短线回撤','小时高位收盘'];
  v.modelWeights=[0.36,-0.09];
  v.modelFormulas={'小时高位收盘':{formula:'closeLocation60m',reason:'收盘位置'}};
  const rows=factorDirectory([], [v], [], []);
  expect(rows.map(r=>r.name)).toEqual(v.modelFeatures);
  expect(rows[1]).toMatchObject({formula:'closeLocation60m',key:'signal/3/model-1',versionIds:[3]});
  expect(rows[1].description).toContain('-0.09000');
});
