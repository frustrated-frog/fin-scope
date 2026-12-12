"""Point-in-time industry flows from Market Pulse. No stock-level flow is inferred."""
from datetime import date, datetime, time
import json
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, RootModel, model_validator
from pydantic.alias_generators import to_camel

from finscope_market_data.forecast.trading_calendar import previous_session
from finscope_market_data.overnight.pool_risk import digest

PREFIX = 'overnight-industry-flow-v1|'
SectorCode = Annotated[str, Field(pattern=r'^881[0-9]{3}$')]


class IndustryFlow(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, extra='forbid', allow_inf_nan=False)
    business_date: date
    calculated_at: datetime
    net_inflow: dict[SectorCode, float] = Field(min_length=1, max_length=256)

    @model_validator(mode='after')
    def check_close(self):
        if (self.calculated_at.tzinfo is not None or self.calculated_at.date() != self.business_date
                or self.calculated_at.time() < time(15)):
            raise ValueError('仅接受同日收盘后生成的行业资金快照')
        return self


class FlowArchive(RootModel):
    root: list[IndustryFlow] = Field(min_length=1, max_length=130)

    @model_validator(mode='after')
    def unique_dates(self):
        if len({row.business_date for row in self.root}) != len(self.root):
            raise ValueError('同批行业快照日期重复')
        return self


def sync(automation, archive):
    received = automation.clock()
    if any(row.business_date >= received.date() for row in archive.root):
        raise ValueError('行业资金同步仅接受早于今天的档案')
    rows = []
    for day in archive.root:
        payload = day.model_dump(mode='json', by_alias=True)
        payload['receivedAt'] = received.isoformat()
        rows.append((PREFIX + str(day.business_date), json.dumps({**payload, 'checksum': digest(payload)})))
    with automation.store.store.connect() as db:
        before = db.total_changes
        db.executemany('INSERT OR IGNORE INTO overnight_automation_meta(key,payload) VALUES(?,?)', rows)
        return {'processed': len(rows), 'inserted': db.total_changes - before, 'receivedAt': received.isoformat()}


def prior(db, day, through):
    """First arrival wins. Replay can only use a prior close published in its own session."""
    previous = previous_session(date.fromisoformat(day))
    if previous is None:
        return None
    row = db.execute('SELECT payload FROM overnight_automation_meta WHERE key=?', (PREFIX + str(previous),)).fetchone()
    if not row:
        return None
    record = json.loads(row[0])
    checksum = record.pop('checksum', None)
    if (record.get('businessDate') != str(previous) or checksum != digest(record)
            or record['receivedAt'] > through.isoformat()):
        return None
    return record
