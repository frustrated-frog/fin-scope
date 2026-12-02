"""Original A03 portfolio policy and decision prompt."""
from copy import deepcopy
import json
from pydantic import BaseModel, ConfigDict, Field
from ..research import DECISION_MODEL, QUANT_EFFORT
from ..alpha_trials import lot
CAP=10000

class Target(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str
    weight: float = Field(gt=0, le=1 / 3, allow_inf_nan=False)
    reason: str = Field(min_length=1, max_length=1000)


class Allocation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=1, max_length=2000)
    targets: list[Target] = Field(max_length=3)


def shares(pos):
    return sum(n for _, n in pos["lots"])


def value(book):
    return book["cash"] + sum(shares(p) * p["mark"] for p in book["positions"].values())


def constraints(pair, key):
    book = pair["books"][key]
    peak = max([CAP] + [r[key] for r in pair["curve"]])
    halted = any(r.get(key + "Halt") for r in pair["curve"]) or value(book) <= peak * 0.90
    exits = {}
    for c, p in book["positions"].items():
        reason = (
            "组合触及 10% 回撤"
            if halted
            else "持有期满"
            if len(pair["curve"]) - p["start"] >= pair["spec"]["days"]
            else "收盘触及止损"
            if p["mark"] <= p["entry"] * (1 - pair["spec"]["stop"] / 100)
            else ""
        )
        if reason:
            exits[c] = reason
    return halted, exits


def build_block(pair, key, universe, day, ask):
    book = pair["books"][key]
    pos = book["positions"]
    equity = value(book)
    halted, forced = constraints(pair, key)
    rows = {r["code"]: r for r in universe}
    offered = [r for r in universe if r["code"] not in pos and r["price"] * lot(r["code"]) + 5 <= equity / 3][
        :20
    ]
    universe_by_code = {r["code"]: r for r in offered}
    for code, p in pos.items():
        universe_by_code[code] = dict(
            code=code,
            name=p["name"],
            sector=p["sector"],
            price=p["mark"],
            signal=rows.get(code, {}).get("signal", "已持有；今日无正信号"),
        )
    desired = {c: (shares(p), "按原仓持有") for c, p in pos.items() if c not in forced}
    reason = "持仓按原规则延续，空余名额从正分候选依次等额买入"
    state = "固定规则"
    if not halted and key == "fixed":
        sectors = {pos[c]["sector"] for c in desired}
        for r in offered:
            if len(desired) >= 3:
                break
            if r["sector"] not in sectors:
                n = int((equity / 3 - 5) / r["price"] / lot(r["code"])) * lot(r["code"])
                desired[r["code"]] = (n, r["signal"])
                sectors.add(r["sector"])
    elif not halted and key == "managed" and (offered or desired):
        context = dict(
            asOf=day,
            signals=offered,
            positions=pos,
            heldSignals={c: universe_by_code[c] for c in pos},
            mandatoryExit=forced,
            cash=book["cash"],
            equity=equity,
            spec=pair["spec"],
        )
        try:
            decision = ask(
                Allocation,
                "为本地模拟组合设计今天开盘的完整目标持仓，中文解释机会、成本、风险及不交易原因。仅从 signals 和可继续持有的 positions 中选。最多3股，每行业1只，每股权重小数最多0.3333，剩余留现金。未列原持仓将卖出。权重包含预留的买入佣金，最低佣金5元。整手换算、预计成交金额、费用与现金由系统计算，文字只解释选股、目标权重与相应风险，不自行估算股数或余额。"
                + json.dumps(context, ensure_ascii=False),
            )
            allocation = {}
            sectors = set()
            for t in decision.targets:
                r = universe_by_code.get(t.code)
                if not r or t.code in forced or t.code in allocation or r["sector"] in sectors:
                    raise ValueError("标的、强制退出或行业约束不满足")
                unit = lot(t.code)
                allocation[t.code] = (
                    max(0, int((equity * t.weight - 5) / r["price"] / unit)) * unit,
                    t.reason,
                )
                sectors.add(r["sector"])
            desired, reason, state = allocation, decision.reason, "Codex"
        except Exception as e:
            reason = f"模型未形成合规方案（{type(e).__name__}），维持原持仓并执行强制风控"
            state = "降级"
    elif key == "managed" or halted:
        state = "风控规则" if halted else "无可配置标的"
        reason = "账户触及回撤上限" if halted else "没有可负担候选或可继续配置持仓"
    orders = []
    for c in dict.fromkeys([*pos, *desired]):
        p = pos.get(c)
        n = shares(p) if p else 0
        target, note = desired.get(c, (0, forced.get(c, reason)))
        delta = target - n
        if not delta:
            continue
        r = universe_by_code[c]
        orders.append(
            dict(
                code=c,
                name=r["name"],
                sector=r["sector"],
                side="SELL" if delta < 0 else "BUY",
                maxShares=abs(delta),
                budget=max(0, equity / 3 - (n * r["price"])),
                available=day + "T09:30",
                note=note,
            )
        )
    orders.sort(key=lambda o: o["side"] == "BUY")
    return dict(
        orders=orders,
        reason=reason,
        state=state,
        **(dict(model=DECISION_MODEL, reasoningEffort=QUANT_EFFORT) if state == "Codex" else {}),
        equity=equity,
        age=len(pair["curve"]),
        targets={c: n for c, (n, _) in desired.items()},
        book=deepcopy(book),
    )


