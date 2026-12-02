import { useState } from 'react';
import { riskModels, type RiskModel } from './portfolioPlanTypes';

export const allocationMethods = {
  FIXED: '固定预算',
  EQUAL: '等权资本',
  MIN_VARIANCE: '最小方差',
  RISK_PARITY: '策略风险平价',
  UTILITY: '均值方差效用',
  DYNAMIC_BUDGET: '动态风险预算',
  CAPACITY: '流动性容量约束',
};
export const cycles = { WEEKLY: '每周', MONTHLY: '每月', QUARTERLY: '每季度' };
export const twoPeriodNote = '两期共用收益预测、协方差和仓位约束，分别计算调仓成本。本次只执行第一期。';
export const objectives = {
  MIN_VARIANCE: '最小方差',
  MAX_SHARPE: '最大夏普',
  MAX_UTILITY: '最大效用',
  ROBUST_UTILITY: '稳健效用',
  TWO_PERIOD: '两期联合优化',
};
export const forecasts = {
  HISTORICAL: '历史均值',
  SHRUNK: '收缩均值',
  FACTOR: '六因子隐含收益',
  BLACK_LITTERMAN: 'Black–Litterman',
};
export const costModels = { LINEAR: '线性费率', LOT: '整手与最低佣金', IMPACT: '含流动性冲击' };
type Member = { id: number; name: string };
type Policy = { version: number; second?: number; split: number; riskModel?: RiskModel; riskDays: number };
export type CapitalPolicy = {
  method: keyof typeof allocationMethods;
  cycle: keyof typeof cycles;
  window: number;
  cap: number;
  reserve: number;
  members: Record<string, number>;
  capacities: Record<string, number>;
  riskBudgets: Record<string, number>;
  aversion: number;
  costs: number;
};
export type Investment = {
  objective: keyof typeof objectives;
  costs: keyof typeof costModels;
  feeBps: number;
  stockCycle: string;
  riskFree: number;
  forecast: {
    model: keyof typeof forecasts;
    horizon: number;
    prior: string;
    aversion: number;
    uncertainty: number;
    views: { asset: string; relativeTo: string | null; periodReturn: number; confidence: number; formedAt?: string; effective?: string; expires?: string }[];
  };
};
const entries = (v: Record<string, string>) =>
  Object.entries(v).map(([key, label]) => (
    <option key={key} value={key}>
      {label}
    </option>
  ));
function Numeric({
  name,
  label,
  value,
  min,
  max,
  step = 'any',
}: {
  name: string;
  label: string;
  value?: number;
  min: number;
  max: number;
  step?: string;
}) {
  return (
    <label>
      {label}
      <input
        type="number"
        name={name}
        defaultValue={value}
        min={min}
        max={max}
        step={step}
        required={value !== undefined}
      />
    </label>
  );
}

export function parsePolicies(form: FormData, policy: Policy) {
  const num = (key: string) => Number(form.get(key));
  const str = (key: string) => String(form.get(key) ?? '');
  let capitalPolicy: CapitalPolicy | undefined;
  let investment: Investment | undefined;
  if (form.has('capitalEnabled')) {
    const members: Record<string, number> = {},
      capacities: Record<string, number> = {},
      riskBudgets: Record<string, number> = {};
    for (const id of form.getAll('memberId').map(String)) {
      members[id] = num('amount-' + id);
      if (str('capacity-' + id)) {
        capacities[id] = num('capacity-' + id);
      }
      riskBudgets[id] = num('budget-' + id);
    }
    const sum = Object.values(members).reduce((a, b) => a + b, 0);
    for (const key of Object.keys(members)) {
      members[key] /= sum;
    }
    capitalPolicy = {
      method: str('allocationMethod') as CapitalPolicy['method'],
      cycle: str('allocationCycle') as CapitalPolicy['cycle'],
      window: num('allocationWindow'),
      aversion: num('allocatorAversion'),
      costs: num('capitalCosts'),
      reserve: num('reserve') / 100,
      cap: num('memberCap') / 100,
      members,
      capacities,
      riskBudgets,
    };
  }
  if (form.has('investmentEnabled')) {
    policy.riskModel = str('savedRiskModel') as RiskModel;
    policy.riskDays = num('savedRiskDays');
    const views = form.getAll('viewAsset').map((asset, i) => ({
      asset: String(asset),
      formedAt: String(form.getAll('formedAt')[i]),
      effective: String(form.getAll('effective')[i]),
      expires: String(form.getAll('expires')[i]),
      relativeTo: String(form.getAll('viewRelative')[i]) || null,
      periodReturn: Number(form.getAll('viewReturn')[i]) / 100,
      confidence: Number(form.getAll('viewConfidence')[i]) / 100,
    }));
    investment = {
      objective: str('objective') as Investment['objective'],
      costs: str('costModel') as Investment['costs'],
      feeBps: num('feeBps'),
      stockCycle: str('stockCycle'),
      riskFree: num('riskFree') / 100,
      forecast: {
        model: str('forecastModel') as Investment['forecast']['model'],
        prior: str('prior'),
        horizon: num('horizon'),
        aversion: num('riskAversion'),
        uncertainty: num('uncertainty'),
        views,
      },
    };
  }
  return { ...(capitalPolicy && { capitalPolicy }), ...(investment && { investment }) };
}

export function CapitalPolicyFields({
  policy,
  choices,
  member,
  capitalDesk,
}: {
  policy: Policy;
  choices: Member[];
  member: (id: number) => string;
  capitalDesk: boolean;
}) {
  const [enabled, setEnabled] = useState(capitalDesk),
    [invest, setInvest] = useState(false);
  const [extra, setExtra] = useState<number[]>([]),
    [addId, setAddId] = useState('');
  const [objective, setObjective] = useState('MAX_UTILITY');
  const [model, setModel] = useState('SHRUNK'),
    [viewIds, setViews] = useState<number[]>([]);
  const ids = [...new Set([policy.version, ...(policy.second ? [policy.second] : []), ...extra])];
  const available = choices.filter((v) => !ids.includes(v.id));
  return (
    <div className="cm-settings">
      <label>
        <input
          type="checkbox"
          name="capitalEnabled"
          checked={enabled}
          onChange={(e) => setEnabled(e.target.checked)}
        />
        策略资本政策
      </label>
      {enabled && (
        <>
          <div className="cm-fields">
            <label>
              资本配置方法<select name="allocationMethod">{entries(allocationMethods)}</select>
            </label>
            <label>
              策略间调拨周期
              <select defaultValue="MONTHLY" name="allocationCycle">
                {entries(cycles)}
              </select>
            </label>
            <Numeric name="allocationWindow" label="策略净值窗口（日）" value={20} min={5} max={120} step="1" />
            <Numeric name="allocatorAversion" label="资本效用风险厌恶" value={3} min={0.001} max={50} />
            <Numeric name="capitalCosts" label="资本调拨惩罚（bp）" value={10} min={0} max={500} />
            <Numeric name="reserve" label="现金预留（%）" value={0} min={0} max={99.99} />
            <Numeric name="memberCap" label="单策略上限（%）" value={100} min={0.01} max={100} />
          </div>
          <div className="cm-scroll">
            <table>
              <thead>
                <tr>
                  <th>成员策略</th>
                  <th>初始资金配比</th>
                  <th>风险预算配比</th>
                  <th>容量上限（元）</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {ids.map((id) => (
                  <tr key={id}>
                    <th>
                      {member(id)}
                      <input type="hidden" name="memberId" value={id} />
                    </th>
                    <td>
                      <input
                        aria-label={member(id) + '初始配比'}
                        type="number"
                        required
                        min=".001"
                        step="any"
                        name={'amount-' + id}
                        defaultValue={
                          id === policy.version
                            ? policy.second
                              ? policy.split
                              : 100
                            : id === policy.second
                              ? 100 - policy.split
                              : 50
                        }
                      />
                    </td>
                    <td>
                      <input
                        aria-label={member(id) + '风险配比'}
                        type="number"
                        name={'budget-' + id}
                        required
                        min=".001"
                        step="any"
                        defaultValue="1"
                      />
                    </td>
                    <td>
                      <input
                        aria-label={member(id) + '容量上限'}
                        type="number"
                        name={'capacity-' + id}
                        min=".01"
                        step=".01"
                        placeholder="按政策计算"
                      />
                    </td>
                    <td>
                      {extra.includes(id) && (
                        <button type="button" onClick={() => setExtra(extra.filter((v) => v !== id))}>
                          移除
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {available.length > 0 && ids.length < 16 && (
            <div className="cm-add">
              <select aria-label="可添加的策略" value={addId} onChange={(e) => setAddId(e.target.value)}>
                <option value="">选择更多成员</option>
                {available.map((v) => (
                  <option value={v.id} key={v.id}>
                    {v.name} · #{v.id}
                  </option>
                ))}
              </select>
              <button
                type="button"
                disabled={!addId}
                onClick={() => {
                  setExtra([...extra, Number(addId)]);
                  setAddId('');
                }}
              >
                添加成员
              </button>
            </div>
          )}
        </>
      )}
      <label>
        <input
          type="checkbox"
          name="investmentEnabled"
          checked={invest}
          onChange={(e) => setInvest(e.target.checked)}
        />
        收益与风险优化政策
      </label>
      {invest && (
        <>
          <div className="cm-fields">
            <label>
              预期收益模型
              <select name="forecastModel" value={model} onChange={(e) => setModel(e.target.value)}>
                {entries(forecasts)}
              </select>
            </label>
            <label>
              协方差模型
              <select name="savedRiskModel" defaultValue={policy.riskModel ?? 'SAMPLE'}>
                {entries(riskModels)}
              </select>
            </label>
            <Numeric
              name="savedRiskDays"
              label="股票风险窗口（日）"
              value={Math.max(20, policy.riskDays)}
              min={5}
              max={60}
              step="1"
            />
            <label>
              优化目标
              <select name="objective" value={objective} onChange={(e) => setObjective(e.target.value)}>
                {entries(objectives)}
              </select>
            </label>
            <label>
              成本估计<select name="costModel">{entries(costModels)}</select>
            </label>
            <Numeric name="feeBps" label="单边成本（bp）" value={10} min={0} max={500} />
            <label>
              股票配置周期
              <select name="stockCycle">
                <option value="DAILY">每日</option>
                <option value="WEEKLY">每周</option>
              </select>
            </label>
            <Numeric name="horizon" label="预测期限（日）" value={63} min={1} max={252} step="1" />
            <Numeric name="riskAversion" label="效用风险厌恶系数" value={3} min={0.001} max={50} />
            <Numeric name="uncertainty" label="估计误差倍数" value={1} min={0} max={5} />
            <Numeric name="riskFree" label="年化无风险利率（%）" value={0} min={0} max={25} />
            <label>
              收益先验
              <select name="prior">
                <option value="REFERENCE">策略参考组合</option>
                <option value="MARKET_CAP">历史市值权重</option>
              </select>
            </label>
          </div>
          {objective === 'TWO_PERIOD' && <p className="ds-note">{twoPeriodNote}</p>}
          {model === 'BLACK_LITTERMAN' && (
            <>
              <p className="ds-note">
                按北京时间收盘筛选有效观点，相关股票须同时入选。添加同一标的或同一配对的新版本，生效后取代旧版。相对观点使用两只股票在预测期限内的收益差。
              </p>
              {viewIds.map((id) => (
                <div className="cm-fields" key={id}>
                  <label>
                    观点股票代码
                    <input name="viewAsset" pattern="[0-9]{6}" required maxLength={6} />
                  </label>
                  <label>
                    相对股票（可选）
                    <input name="viewRelative" pattern="[0-9]{6}" maxLength={6} />
                  </label>
                  <label>形成时间（北京）<input name="formedAt" type="datetime-local" required /></label>
                  <label>生效日<input name="effective" type="date" required /></label>
                  <label>最后有效日<input name="expires" type="date" required /></label>
                  <Numeric name="viewReturn" label="期限收益（%）" value={1} min={-100} max={200} />
                  <Numeric name="viewConfidence" label="置信度（%）" value={50} min={0} max={100} />
                  <button type="button" onClick={() => setViews(viewIds.filter((i) => i !== id))}>
                    删除观点
                  </button>
                </div>
              ))}
              <button
                type="button"
                disabled={viewIds.length >= 8}
                onClick={() => setViews([...viewIds, Math.max(0, ...viewIds) + 1])}
              >
                添加投资观点
              </button>
            </>
          )}
        </>
      )}
    </div>
  );
}
