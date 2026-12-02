"""Historical FinScope news versions. Availability is the latest of publication, ingestion and revision."""

from collections import defaultdict
from contextlib import closing
from datetime import date, timedelta
import re
import sqlite3

ADVERSE = re.compile(
    "被立案|收到立案|涉嫌重大|涉嫌信息披露违法|重大违法|退市风险警示|债务逾期|债券违约|终止重大|业绩预亏|预计亏损|合同终止|终止合同"
)
# A tender won for an operating project or a signed seller-side agreement.
AWARD = re.compile("中标.{0,45}(?:项目|工程|标段|采购|供货|设备|服务|系统|总承包)|(?:项目|工程|设备|服务).{0,12}中标")
SELLER = re.compile(
    "(?:签订|签署).{0,22}(?:供货|供销|销售)(?:协议|合同)|"
    "(?:作为|系)(?:总承包方|承包方|施工方).{0,20}(?:签订|签署).{0,20}合同|"
    "(?:签订|签署).{0,12}(?:销售订单|供货订单)|(?:取得|获得|获|收到|斩获).{0,16}(?:销售|供货|批量|量产)订单"
)
NON_OPERATING = re.compile(
    "互换便利|SFISF|质押式回购|建设用地|土地出让|土地使用权|借款|贷款|债券|资产收购|股权转让|"
    "累计中标|累计签订|季度.{0,12}中标|招标人|采购方为本公司|作为采购方|作为买方"
)
APPROVAL = re.compile(
    "获.{0,12}(?:药品|中成药|医疗器械)注册证|(?:新药|适应症|药品|药物|注射液|胶囊|片剂).{0,30}获批(?:上市|生产)"
)
EXCLUDE = re.compile(
    "未中标|未获批|尚未|拟中标|拟签|预中标|中标候选|不涉及|否认|网传|不属实|传闻|澄清|取消|终止|解除|意向|拟获批"
)
REVOKED = re.compile(
    "取消中标|未中标|中标无效|撤销.{0,6}(?:中标|批准|注册证)|终止.{0,4}(?:合同|订单)|(?:合同|订单).{0,4}终止"
)
DENIAL = re.compile("未被立案|未收到立案|不存在.{0,8}(?:债务逾期|重大违法|退市风险)|未发生.{0,6}违约")


def issuer_event(rest):
    if ADVERSE.search(rest) and not DENIAL.search(rest):
        return "重大不利"
    if REVOKED.search(rest):
        return "催化撤销"
    if EXCLUDE.search(rest):
        return None
    if APPROVAL.search(rest):
        return "监管批准"
    if not NON_OPERATING.search(rest) and (AWARD.search(rest) or SELLER.search(rest)):
        return "合同订单"
    return None


def active_benefits(events, since):
    # Without an authoritative contract ID, conflicting issuer-level reports block entry.
    if any(n["kind"] in ("重大不利", "催化撤销") for n in events):
        return []
    return [n for n in events if n["kind"] in ("合同订单", "监管批准") and n["published"] >= since]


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
            kind = issuer_event(rest)
            if kind and published >= start:
                out[code].append(dict(id=id_, at=stamp, published=published, title=title, kind=kind))
        for items in out.values():
            items.sort(key=lambda n: (n["at"], n["id"]))
        return out, feeds


class FrozenNews:
    """Freeze only matched issuer events and feed coverage for this fixed comparison."""

    def __init__(self, root, database, first, last):
        import json

        self.file = root / f"alpha-news-windows-v2-{first}-{last}.json"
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
