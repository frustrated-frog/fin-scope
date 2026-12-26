"""Post-hoc reconciliation of actual research books, in cents. This is not a factor regression."""
import argparse
from collections import Counter
from datetime import datetime
import gzip
import json
from pathlib import Path

from ..paper import cross_experiment_archive as sealed
from . import archive, forward, market, quality_archive, quality_followup, quality_review, results, verify
from .quality_scores import PRIMARY, RULES

VERSION = "selection-attribution-v1"
GROUPS = ("added", "omitted", "shared")


def summarize(totals, capital):
    gain = sum(totals.values())
    return dict(net=gain/capital, **{k: totals[k]/capital for k in GROUPS})


def reconcile(candidate, original):
    capital = verify.cents(original["capital"])
    if not capital or capital != verify.cents(candidate["capital"]):
        raise ValueError("归因的起始本金必须一致且为正")
    totals, codes, latest = Counter(), Counter(), {}
    years = {}
    prior = ""
    for left, right, a, b in zip(candidate["curve"], original["curve"], candidate["contributions"],
                                 original["contributions"], strict=True):
        day = left["day"]
        if day != right["day"] or day <= prior:
            raise ValueError("归因日期不一致")
        prior = day
        current = years.setdefault(day[:4], Counter())
        for code in a.keys() | b.keys():
            group = "shared" if code in a and code in b else "added" if code in a else "omitted"
            net = verify.cents(a.get(code, 0)) - verify.cents(b.get(code, 0))
            current[group] += net
            totals[group] += net
            codes[code] += net
            latest[code] = day
        if sum(totals.values()) != verify.cents(left["equity"]) - verify.cents(right["equity"]):
            raise ValueError(f"{day} 逐股贡献差不能还原两账户权益差")
    if not prior:
        raise ValueError("缺少可核对的日账")
    ordered = sorted(codes, key=lambda code: (codes[code], code))
    changes = [dict(code=c, at=latest[c], pnl=codes[c] / 100, contribution=codes[c] / capital) for c in ordered]
    cash = verify.cents(candidate["curve"][-1]["receivable"]) - verify.cents(original["curve"][-1]["receivable"])
    return dict(full=summarize(totals, capital), annual={k: summarize(v, capital) for k, v in years.items()},
                distribution=cash/capital, positive=[r for r in reversed(changes) if r["pnl"] > 0][:5],
                negative=[r for r in changes if r["pnl"] < 0][:5])


def attach_names(root, data):
    by_day = {}
    for result in data.values():
        for item in (*result["positive"], *result["negative"]):
            by_day.setdefault(item["at"], []).append(item)
    for day, entries in by_day.items():
        path = root / archive.FOLDER / "batches" / (day.replace("-", "") + ".zip")
        codes, quotes, _, _ = market.decode(archive.read_package(path), day)
        names = {k: v.decode("gbk") for k, v in zip(codes, quotes["name"], strict=True)}
        for item in entries:
            item["name"] = names.get(item["code"])


def paired_books(root, baseline, revised, followup):
    original = quality_archive.baseline_path(root, baseline["launches"][0])
    cost = baseline["launches"][0]["accounts"]["EP_ONLY"]["base"]["costRate"]
    output = {}
    for records, directory, keys in (
        (revised, quality_archive.folder(root, revised=True), RULES),
        (followup, quality_followup.folder(root), quality_followup.RULES),
    ):
        row = records["launches"][0]
        books = json.loads(gzip.decompress(quality_archive.proof_bytes(directory, row["proof"])))
        for key in keys:
            output[key] = reconcile(books[key]["base"], original)
            output[key]["costSaving"] = cost - row["accounts"][key]["base"]["costRate"]
    attach_names(root, output)
    return output


def identity(followup):
    return dict(version=VERSION, followup=followup["digest"], parent=followup["parent"])


def location(root):
    return quality_followup.folder(root) / (VERSION + ".json")


def validate(data, baseline, revised, followup):
    net = baseline["launches"][0]["accounts"]["EP_ONLY"]["base"]["net"]
    for key in (*RULES, *quality_followup.RULES):
        item = data[key]
        actual = revised if key in RULES else followup
        full = item["full"]
        difference = actual["launches"][0]["accounts"][key]["base"]["net"] - net
        if (abs(full["net"] - difference) > 1e-10 or abs(sum(full[k] for k in GROUPS) - difference) > 1e-10
                or abs(sum(year["net"] for year in item["annual"].values()) - difference) > 1e-10):
            raise ValueError("逐日换股归因与净值差不符")


def read(root, baseline, revised, followup):
    path = location(root)
    if not path.exists() and not path.is_symlink():
        return None
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024**2:
        raise ValueError("换股归因档案无效")
    item = sealed.read(path, identity(followup))
    validate(item["result"], baseline, revised, followup)
    return dict(rows=item["result"], digest=item["digest"], **item["identity"])


def run(root):
    baseline = forward.load_baseline(root)
    dates = results.read(root)["study"]["dates"]
    initial = quality_archive.read(root, baseline, dates)
    if not initial:
        raise ValueError("需要先封存质量成长研究")
    revised = quality_review.public(root, baseline, dates, initial)
    followup = quality_followup.read(root, revised, baseline, dates)
    if not followup:
        raise ValueError("请先运行缺数排序对照")
    data = paired_books(root, baseline, revised, followup)
    validate(data, baseline, revised, followup)
    sealed.publish(location(root), identity(followup), datetime.now(archive.ZONE), data)
    return read(root, baseline, revised, followup)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="逐股对账，按当日归因明细分解与原组合之间的收益差")
    parser.add_argument("--root", type=Path, default=Path("data"))
    report = run(parser.parse_args().root)
    print(report["digest"], report["rows"][PRIMARY]["full"])
