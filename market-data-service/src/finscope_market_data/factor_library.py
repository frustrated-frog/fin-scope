"""Published close-to-close A-share factor returns. Default series uses CSI 300 and rolling valuation membership."""
from contextlib import closing
from datetime import timedelta
import json
import sqlite3

from . import pricing_factors
from .research_panel import PanelQuery, build_panel
from .risk_factors import SHANGHAI

VERSION = "CN_STYLE_CLOSE_V1"
DB = "pricing-factor-returns.db"


def catalog():
    items = [dict(key="market", name="市场", rule="基准收盘收益 − 日无风险利率")]
    items.extend(dict(key=k, name=v[0], rule=v[1]) for k,v in pricing_factors.STYLES.items())
    return items


def read(root, start, end):
    path = root / DB
    if not path.exists():
        return {}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='factor_day'").fetchone():
            return {}
        return {d: json.loads(payload) for d, payload in db.execute(
            "SELECT day,payload FROM factor_day WHERE version=? AND day BETWEEN ? AND ? ORDER BY day",
            (VERSION, str(start), str(end)))}


def publish(root, rows, started):
    with closing(sqlite3.connect(root / DB, timeout=30)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS factor_day(version TEXT,day TEXT,computed TEXT,payload TEXT,
                      PRIMARY KEY(version,day))""")
        db.executemany("""INSERT INTO factor_day VALUES(?,?,?,?) ON CONFLICT(version,day) DO UPDATE
            SET computed=excluded.computed,payload=excluded.payload WHERE excluded.computed>=factor_day.computed""",
            ((VERSION, r["day"], started, json.dumps(r, ensure_ascii=False, allow_nan=False))
             for r in rows if r["formed"] and r["prior"]))


def refresh(root, store, start, end, now):
    query = PanelQuery(start=start-timedelta(days=7), end=end, universe="VALUATION")
    panel = build_panel(root, store, query, now)
    rows = pricing_factors.build(panel, 0., days=[d for d in panel.dates if d >= str(start)])
    publish(root, rows, now.astimezone(SHANGHAI).isoformat())
    return rows


def series(root, panel, query, rf):
    rolling = query.universe == "VALUATION" and query.poolDay is None
    if not panel.dates or not (rolling and query.market == "ALL" and query.benchmark == "SH:000300"):
        return pricing_factors.build(panel, rf, rolling)
    saved = read(root, panel.dates[0], panel.dates[-1])
    missing = [d for d in panel.dates if d not in saved]
    calculated = pricing_factors.build(panel, 0., rolling, missing)
    saved.update((r["day"],r) for r in calculated)
    for row in saved.values():
        if row["values"]["market"] is not None:
            row["values"]["market"] -= rf
    return [saved[d] for d in panel.dates]
