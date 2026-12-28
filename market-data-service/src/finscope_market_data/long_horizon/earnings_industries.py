"""Frozen dated CNI sector files. No downloads or assumptions about today's constituents."""
import argparse
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from pathlib import Path
import re

from ..paper import cross_experiment_archive as sealed
from . import archive, quality_archive

VERSION = "cni-peer-groups-v1"
ORIGIN = "https://www.cnindex.com.cn/zh_information/notices_news/"


@dataclass(frozen=True)
class Listing:
    path: str
    effective: str
    modified: str
    count: int
    digest: str

    @property
    def cutoff(self):
        # All five publication dates precede or coincide with implementation.
        return max(self.effective, self.modified)

    @property
    def filename(self):
        return Path(self.path).name

    def identity(self):
        return dict(version=VERSION, url=ORIGIN + self.path, effective=self.effective,
                    modified=self.modified, count=self.count, digest=self.digest)


EDITIONS = (
    Listing("2018/201806/P020191213349069604780.xlsx", "2018-06-11", "2018-06-11", 3521,
            "dcdbddd3c0ba30aaa7cac8508828f941824f05b0180106361c4c10b99df6774c"),
    Listing("2019/201906/P020191213348876987112.xlsx", "2019-06-17", "2019-07-08", 3624,
            "7006ab2e677723125d8115eb4a4082213d200331bf68b79cea12f56a439aa918"),
    Listing("2020/202006/W020200602363307535382.xlsx", "2020-06-15", "2020-06-01", 3837,
            "5e33e4e6e1153fbcaec95e46c9283e8de6ad914897eac0c37dcc5a527e148af3"),
    Listing("2021/202105/W020210531754902713141.xlsx", "2021-06-15", "2021-05-30", 4301,
            "a7922cc409589fd2cea78a109099d3d3fcc921916c5a088091f5e5b4bc591eaf"),
    Listing("2022/202205/W020220118122374782278.xlsx", "2022-06-13", "2022-12-27", 4724,
            "0247b22afdd081375f4b48e11c239521f09c8d259b4964334829a569c5cbb6cf"),
)


def folder(root):
    return root / archive.FOLDER / VERSION


def as_of(day):
    known = [row for row in EDITIONS if row.cutoff < day]
    if not known:
        raise ValueError("没有早于本次信号的行业名单")
    return known[-1]


def members(rows, count):
    header = next(rows)
    if "上市公司名称" not in header:
        header = next(rows)
    pos = header.index("A股代码" if "A股代码" in header else "证券代码")
    sector = header.index("二级行业编码")
    codes = {}
    for row in rows:
        code = row[pos]
        if code is None or not re.fullmatch(r"[036][0-9]{5}", str(code)):
            continue
        if not isinstance(code, str) or code in codes or not re.fullmatch(r"C[0-9]{4}", str(row[sector])):
            raise ValueError("国证行业名单中证券重复或行业编码无效")
        codes[code] = row[sector]
    if len(codes) != count:
        raise ValueError("国证沪深名单数量与登记不符")
    return codes


def raw_file(path, listing):
    raw = quality_archive.checked(path, 1)
    if archive.fingerprint(raw) != listing.digest:
        raise ValueError(f"{listing.filename} 行业附件与核对版不一致，禁止替换")
    return raw


def parse(raw, listing):
    # The existing ecosystem extra supplies openpyxl. The desk and offline replay never import it.
    from openpyxl import load_workbook
    with closing(load_workbook(BytesIO(raw), read_only=True, data_only=True)) as book:
        if str(book.properties.modified.date()) != listing.modified:
            raise ValueError("行业资料修订日期异常")
        return members(book.active.values, listing.count)


def load(root):
    result, receipts = {}, []
    for item in EDITIONS:
        path = folder(root) / item.filename
        raw_file(path, item)
        receipt = path.with_suffix(".json")
        quality_archive.checked(receipt, 1)
        record = sealed.read(receipt, item.identity())
        codes = record["result"]
        if (len(codes) != item.count or any(not re.fullmatch(r"[036][0-9]{5}", k)
                                           or not re.fullmatch(r"C[0-9]{4}", v) for k, v in codes.items())):
            raise ValueError("行业名单缺失或代码异常")
        result[item.cutoff] = codes
        receipts.append(dict(cutoff=item.cutoff, digest=record["digest"], count=item.count))
    return result, receipts


def prepare(root, source=None):
    for item in EDITIONS:
        directory = folder(root)
        raw = raw_file((source or directory) / item.filename, item)
        normalized = parse(raw, item)
        path = directory / item.filename
        if source:
            archive.publish(path, raw)
            sealed.publish(path.with_suffix(".json"), item.identity(), datetime.now(archive.ZONE), normalized)
        quality_archive.checked(path.with_suffix(".json"), 1)
        if normalized != sealed.read(path.with_suffix(".json"), item.identity())["result"]:
            raise ValueError("行业原件与代码映射不符")
    return load(root)[1]


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="导入五版已核对的国证行业附件，省略导入目录时逐行核对本地原件")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--import-from", type=Path)
    args = cli.parse_args()
    print(prepare(args.root, args.import_from))
