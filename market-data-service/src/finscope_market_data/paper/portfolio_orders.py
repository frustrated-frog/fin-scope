"""Managed order journal, recorded in the same transaction as the account and fills."""

from datetime import date, datetime
import json
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field


SCHEMA = """
CREATE TABLE IF NOT EXISTS portfolio_order (
    id INTEGER NOT NULL, source TEXT NOT NULL, plan_at TEXT NOT NULL,
    code TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY(id,source,plan_at,code));
"""


def store(db, pid, source, orders):
    db.executemany(
        """INSERT INTO portfolio_order VALUES(?,?,?,?,?) ON CONFLICT(id,source,plan_at,code)
           DO UPDATE SET body=excluded.body""",
        [(pid, source, o["planAt"], o["code"], json.dumps(o, ensure_ascii=False, allow_nan=False)) for o in orders],
    )


class OrderQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Literal["history", "account"]
    day: date | None = None


class Amendment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    planAt: datetime
    code: str = Field(min_length=1, max_length=24)
    done: int = Field(ge=0)
    quantity: int = Field(gt=0)
    remaining: int = Field(ge=0)


def read(lab, pid, query):
    with lab.db() as db:
        if not db.execute("SELECT 1 FROM portfolio_policy WHERE id=?", (pid,)).fetchone():
            raise HTTPException(404, "组合不存在")
        batches = [r[0] for r in db.execute(
            "SELECT DISTINCT plan_at FROM portfolio_order WHERE id=? AND source=? ORDER BY plan_at DESC",
            (pid, query.source))]
        # Old snapshots can show the last known batch but cannot reconstruct child submissions.
        table, column, prefix = (("portfolio_account", "state", "$") if query.source == "account"
                                 else ("portfolio_policy", "history", "$.snapshot"))
        row = db.execute(f"SELECT json_extract({column},?),json_extract({column},?) FROM {table} WHERE id=?",
                         (prefix + ".lastOrders", prefix + ".orders", pid)).fetchone() if not batches else None
        legacy = {(o["planAt"], o["code"]): o for raw in (row or ()) for o in json.loads(raw or "[]") if o.get("planAt")}
        days = sorted({b[:10] for b in batches} | {b[:10] for b, _ in legacy}, reverse=True)
        day = query.day.isoformat() if query.day else next(iter(days), None)
        orders = []
        if day:
            orders = [json.loads(r[0]) for r in db.execute(
                """SELECT body FROM portfolio_order WHERE id=? AND source=? AND plan_at BETWEEN ? AND ?
                   ORDER BY plan_at DESC,code""", (pid, query.source, day + "T00", day + "T24"))]
            orders.extend(o for (when, _), o in legacy.items() if when[:10] == day)
    codes = sorted({o["code"] for o in orders})
    return dict(day=day, days=days, orders=orders, stockNames=lab.name_lookup(codes) if codes and lab.name_lookup else {})


def amend(lab, pid, change, now):
    at = now.isoformat()
    with lab.db() as db:
        db.execute("BEGIN IMMEDIATE")
        account = db.execute("SELECT state,lifecycle FROM portfolio_account WHERE id=?", (pid,)).fetchone()
        if not account or account["lifecycle"] != "RUNNING":
            raise HTTPException(409, "该账户当前没有运行中的模拟委托")
        state = json.loads(account["state"])
        order = next((o for o in state["orders"] if o["code"] == change.code and
                      o["planAt"] == change.planAt.isoformat()), None)
        if not order or (order["done"], order["quantity"]) != (change.done, change.quantity):
            raise HTTPException(409, "委托已有更新，请刷新后重试")
        remaining = order["quantity"] - order["done"]
        lot = 200 if change.code.startswith(("688", "689")) else 100
        if change.remaining >= remaining or (change.remaining and change.remaining % lot):
            raise ValueError(f"改量须小于当前余量，且为 {lot} 股的整数倍；撤单请填 0")
        order.setdefault("quantityAtApproval", order["quantity"])
        order.setdefault("amendments", []).append(dict(at=at, before=remaining, after=change.remaining))
        if change.remaining:
            order.update(quantity=order["done"] + change.remaining, status="部分成交" if order["done"] else "待成交", notBefore=at, reason="手动缩减未成交委托", updated=at)
        else:
            order.update(status="已撤销", reason="手动撤销剩余委托", updated=at)
            state["orders"].remove(order)
        replace_latest(state, order)
        store(db, pid, "account", [order])
        db.execute("UPDATE portfolio_account SET state=?,revision=revision+1 WHERE id=?",
                   (json.dumps(state, ensure_ascii=False, allow_nan=False), pid))
    return read(lab, pid, OrderQuery(source="account", day=change.planAt.date()))


def replace_latest(state, order):
    batch = [o for o in state.get("lastOrders", []) if o["planAt"] == order["planAt"] and o["code"] != order["code"]]
    state["lastOrders"] = batch + [order]
