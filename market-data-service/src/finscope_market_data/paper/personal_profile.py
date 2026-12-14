"""Versioned virtual capital and board permissions for the isolated personal research lab."""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .cross_allocation import RankedTargets
from .engine import SHANGHAI, money, one_lot_cost


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False)
    capital: float = Field(default=10000., gt=0, le=100_000_000)
    gem: bool = False
    star: bool = False
    maxWeight: float = Field(default=.30, gt=0, le=1)
    automatic: bool = False

    @field_validator("capital")
    @classmethod
    def cents(cls, amount):
        if money(amount) != amount:
            raise ValueError("本金最多保留两位小数")
        return amount

    def same_terms(self, other):
        return self.model_dump(exclude={"automatic"}) == other.model_dump(exclude={"automatic"})

    def permits(self, code):
        if not isinstance(code, str) or len(code) != 6 or not code.isascii() or not code.isdigit():
            return False
        return (code.startswith(("00", "60")) or self.gem and code.startswith(("300", "301"))
                or self.star and code.startswith(("688", "689")))

    def check(self, codes):
        if any(not self.permits(c) for c in codes):
            raise ValueError("个人账户含未授权证券，已停止生成或撮合委托")


def current(db):
    db.execute("""CREATE TABLE IF NOT EXISTS personal_profile(
        revision INTEGER PRIMARY KEY, settings TEXT NOT NULL, created TEXT NOT NULL)""")
    row = db.execute("SELECT revision,settings FROM personal_profile ORDER BY revision DESC LIMIT 1").fetchone()
    db.execute("""CREATE TABLE IF NOT EXISTS personal_schedule(
        revision INTEGER PRIMARY KEY, enabled INTEGER NOT NULL, updated TEXT NOT NULL)""")
    revision, settings = (row[0], Profile.model_validate_json(row[1])) if row else (1, Profile())
    schedule = db.execute("SELECT enabled FROM personal_schedule WHERE revision=?", (revision,)).fetchone()
    if schedule:
        settings = settings.model_copy(update={"automatic": bool(schedule[0])})
    return revision, settings


def require(db, expected):
    revision, profile = current(db)
    if expected != revision:
        raise ValueError("个人画像版本已变化，请刷新后重试")
    return profile


def save(lab, expected, value):
    with lab.db() as db:
        db.execute("BEGIN IMMEDIATE")
        previous = require(db, expected)
        if previous == value:
            return expected
        now = datetime.now(SHANGHAI).isoformat()
        db.execute("INSERT OR IGNORE INTO personal_profile VALUES(1,?,?)", (Profile().model_dump_json(), now))
        if previous.same_terms(value):
            db.execute("INSERT OR REPLACE INTO personal_schedule VALUES(?,?,?)", (expected, value.automatic, now))
            return expected
        db.execute("INSERT INTO personal_profile VALUES(?,?,?)", (expected + 1, value.model_dump_json(), now))
        return expected + 1


class PersonalRuntime:
    """Keep the dated full-market signal, then reselect inside the permitted opportunity set."""

    def __init__(self, runtime, profile):
        self.runtime = runtime
        self.profile = profile
        self.audit = {}

    def decide_cross_section(self, rows, day, *, capital, control, portfolio):
        profile = self.profile
        if capital != profile.capital:
            raise ValueError("个人模拟本金与冻结画像不一致")
        held = portfolio["positions"]
        profile.check(held)
        prices = portfolio["rawCloses"]
        limit = profile.maxWeight * portfolio["equity"]
        permitted = {c: r for c, r in rows.items() if profile.permits(c)}
        eligible = {c: r for c, r in permitted.items() if c in held or (
            prices.get(c, 0) > 0 and one_lot_cost(c, prices[c]) <= limit)}
        if not control:
            self.audit[day] = {"observed": len(rows), "permitted": len(permitted), "eligible": len(eligible),
                               "excluded": sorted(rows.keys() - permitted.keys())[:12]}
        state = dict(portfolio, rawCloses={c: p for c, p in prices.items() if c in eligible or c in held})
        decision = self.runtime.decide_cross_section(eligible, day, capital=capital, control=control, portfolio=state)
        if decision is None:
            return None
        ranked = isinstance(decision, RankedTargets)
        codes = decision.ranked if ranked else decision.keys()
        profile.check(codes)
        if set(codes) - eligible.keys() - held.keys():
            raise ValueError("个人策略目标不在可交易名单内")
        if ranked:
            return decision.model_copy(update={"maxWeight": min(decision.maxWeight, profile.maxWeight)})
        return {c: min(w, profile.maxWeight) for c, w in decision.items()}
