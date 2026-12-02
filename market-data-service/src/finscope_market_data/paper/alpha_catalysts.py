"""Historical FinScope news versions. Availability is the latest of publication, ingestion and revision."""

from collections import defaultdict
from contextlib import closing
from datetime import date, timedelta
import re
import sqlite3

ADVERSE = re.compile(
    "被立案|收到立案|涉嫌重大|涉嫌信息披露违法|重大违法|退市风险警示|债务逾期|债券违约|终止重大|业绩预亏|预计亏损|合同终止|终止合同"
)
CONTRACT = re.compile("中标|签订.{0,8}(?:合同|订单)|签署.{0,8}(?:采购合同|供货协议)")
APPROVAL = re.compile("获批上市|获.{0,6}注册证|获批生产")
EXCLUDE = re.compile(
    "未中标|未获批|尚未|拟中标|预中标|中标候选|不涉及|否认|传闻|澄清|取消|终止|解除|子公司.{0,8}拟|签订意向"
)
REVOKED = re.compile(
    "取消中标|未中标|中标无效|撤销.{0,6}(?:中标|批准|注册证)|终止.{0,4}(?:合同|订单)|(?:合同|订单).{0,4}终止"
)
DENIAL = re.compile("未被立案|未收到立案|不存在.{0,8}(?:债务逾期|重大违法|退市风险)|未发生.{0,6}违约")


class NewsArchive:
    def __init__(self, path, start, end):
        self.rows = []
        if not path or not path.is_file():
            return
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            self.rows = db.execute(
                """
                SELECT v.report_id,v.version,v.title,r.provider_code,r.published_at,
                       max(r.published_at,r.first_seen_at,v.detected_at) AS available
                FROM news_report_version v JOIN news_report r ON r.id=v.report_id
                WHERE available>=? AND available<? ORDER BY available,v.report_id,v.version
            """,
                (start, str(date.fromisoformat(end) + timedelta(days=1))),
            ).fetchall()

    def window(self, start, cutoff, names):
        # Most recent version of each source item as it was known by the requested close.
        records = {}
        feeds = defaultdict(set)
        for id_, version, title, source, published, stamp in self.rows:
            if stamp > cutoff:
                break
            if stamp >= start:
                records[id_] = (title, stamp, published)
                feeds[stamp[:10]].add(source)
        out = defaultdict(list)
        for id_, (title, stamp, published) in records.items():
            headline = title.strip("【 ")
            # Require a named issuer in the subject; exclude broad commentary and inferred beneficiaries.
            for size in range(min(16, len(headline)), 1, -1):
                code = names.get(headline[:size])
                if code:
                    break
            else:
                continue
            rest = headline[size:].lstrip("：:， ")
            if not rest or rest[0] in "与和、":
                continue
            kind = (
                "重大不利"
                if ADVERSE.search(rest) and not DENIAL.search(rest)
                else "催化撤销"
                if REVOKED.search(rest)
                else None
                if EXCLUDE.search(rest)
                else "合同订单"
                if CONTRACT.search(rest)
                else "监管批准"
                if APPROVAL.search(rest)
                else None
            )
            if kind and published >= start:
                out[code].append(dict(id=id_, at=stamp, published=published, title=title, kind=kind))
        for items in out.values():
            items.sort(key=lambda n: (n["at"], n["id"]))
        return out, feeds


class FrozenNews:
    """Freeze only matched issuer events and feed coverage for this fixed comparison."""

    def __init__(self, root, database, first, last):
        import json

        self.file = root / f"alpha-news-windows-v1-{first}-{last}.json"
        self.source = None
        if self.file.exists():
            self.archive = json.loads(self.file.read_bytes())
        else:
            if not database or not database.is_file():
                raise ValueError("冻结历史催化需要可读取的 FinScope 新闻库")
            self.source = NewsArchive(database, first, last)
            self.archive = {"versions": len(self.source.rows), "windows": {}}

    def window(self, start, cutoff, names):
        key = start + "/" + cutoff
        if self.source is not None:
            events, feeds = self.source.window(start, cutoff, names)
            self.archive["windows"][key] = [dict(events), {d: sorted(v) for d, v in feeds.items()}]
        events, feeds = self.archive["windows"][key]
        return events, defaultdict(set, feeds)

    def seal(self):
        if self.source is not None:
            from .alpha_daily import save

            save(self.file, self.archive)
