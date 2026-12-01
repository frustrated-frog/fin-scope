"""Point-in-time valuation, filing and historical industry joins for the research terminal."""
from bisect import bisect_right
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, time
import json
from pathlib import Path
import sqlite3

from .discovery.daily_matrix import FEATURES, ZONE
from .research_archive import DB_NAME

FUNDAMENTALS = (("cap", "总市值", "元"), ("pe", "市盈率 TTM", "倍"), ("pb", "市净率 MRQ", "倍"),
                ("roe", "加权 ROE", "%"), ("revenue", "营收同比", "%"))
EMPTY = {key: None for key, _, _ in FEATURES}


class FinancialHistory:
    def __init__(self, root, first, end):
        self.valuations = {}
        self.filings = defaultdict(list)
        self.versions = []
        self.industry_changes = defaultdict(list)
        self.industry_names = {}
        self.load_industries(root, end)
        path = root / DB_NAME
        if not path.is_file():
            return
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
            db.execute("BEGIN")
            # Include the preceding vintage to form the first session's investable universe.
            for day, code, name, cap, pe, pb in db.execute("""SELECT day,code,name,cap,pe,pb FROM valuation
                    WHERE day BETWEEN coalesce((SELECT max(day) FROM valuation WHERE day<?),?) AND ?
                    ORDER BY day""", (first, first, end)):
                self.valuations.setdefault(day, {})[code] = (name, cap, pe, pb)
            for period, code, name, notice, revision, effective, roe, revenue, profit in db.execute(
                    "SELECT period,code,name,announced,revision,effective,roe,revenue,profit FROM filing "
                    "WHERE effective<=? ORDER BY effective,period", (end + "T23:59:59.999999",)):
                record = dict(period=period, code=code, name=name, notice=notice, revision=revision,
                              effective=effective, roe=roe, revenue=revenue, profit=profit)
                self.versions.append(record)
                timeline = self.filings[code]
                if not timeline or period >= timeline[-1][1]["period"]:
                    timeline.append((effective, record))

    def load_industries(self, root, end):
        archive = root / "quant" / "industry-membership-history.json"
        catalog = root / "stock-discovery-constituents.json"
        if catalog.is_file():
            self.industry_names = {key: row["sector_name"] for key, row in
                                   json.loads(catalog.read_bytes()).get("sectors", {}).items() if row.get("sector_name")}
        if archive.is_file():
            for row in json.loads(archive.read_bytes()):
                if row["available_on"] <= end:
                    self.industry_changes[row["available_on"]].append((row["industry"], row["codes"]))

    def industries(self, day):
        active = {}
        for stamp in sorted(self.industry_changes):
            if stamp > day:
                break
            active.update(self.industry_changes[stamp])
        result = {}
        for industry, codes in active.items():
            for code in codes:
                result[code] = None if code in result else self.industry_names.get(industry, industry)
        return result

    def report(self, code, as_of):
        timeline = self.filings.get(code, ())
        i = bisect_right(timeline, as_of, key=lambda row: row[0])
        return timeline[i - 1][1] if i else None

    def market_slices(self, archives, request):
        from .research_panel import stock_key
        latest = {}
        releases = sorted(archives, key=lambda s: (s[0], s[1]))
        pos, latest_day = 0, ""
        base = {}
        for day, valuations in self.valuations.items():
            stamp = datetime.combine(date.fromisoformat(day), time(15), ZONE)
            while pos < len(releases) and releases[pos][0] <= stamp:
                _, source_day, members = releases[pos]
                if source_day >= latest_day:
                    latest_day, latest = source_day, members
                pos += 1
            if request.poolDay and str(request.poolDay) != day:
                continue
            members = {}
            for code, (name, *_rest) in valuations.items():
                key = stock_key(code)
                if not key or request.market != "ALL" and not key.startswith(request.market + ":"):
                    continue
                row = latest.get(key)
                if row is None:
                    if (key, name) not in base:
                        base[key, name] = dict(code=code, name=name, industry=None, values=EMPTY)
                    row = base[key, name]
                members[key] = row
            yield stamp, day, members


def daily_facts(history, members, valuation_day, cutoff):
    valuations = history.valuations.get(valuation_day, {})
    industries = history.industries(valuation_day)
    for key, row in members.items():
        code = row["code"]
        observation = valuations.get(code)
        report = history.report(code, cutoff)
        industry = industries.get(code, row.get("industry"))
        values = dict(cap=observation[1] if observation else None, pe=observation[2] if observation else None,
                      pb=observation[3] if observation else None, roe=report["roe"] if report else None,
                      revenue=report["revenue"] if report else None)
        yield key, industry, values, report
