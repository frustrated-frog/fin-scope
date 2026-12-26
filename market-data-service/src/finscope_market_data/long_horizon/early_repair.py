"""Date-local repair of missing trading days. A later roster is used only for the omission audit."""
import argparse
from collections import Counter
from datetime import datetime
import gzip
from pathlib import Path

import numpy as np

from ..paper import cross_experiment_archive as sealed
from . import archive, early_prices as prices, early_protocol as spec, early_supplement, market

FOLDER = "repaired-v1"
# The two price archives and the company reports use the successor code for the full history.
# Only the older TDX comparisons need to translate the historical symbol.
ALIASES = {"300114": "302132"}


def merge(raw, additional):
    key = np.concatenate([prices.index(raw), prices.index(additional)])
    order = np.argsort(key)
    if (np.diff(key[order]) <= 0).any():
        raise ValueError("补充记录与主行情重复")
    return {k: np.concatenate([v, additional[k].astype(v.dtype)])[order] for k, v in raw.items()}


def limits(data, days, codes, bars):
    rows = np.searchsorted(np.array(days, dtype="datetime64[D]"), data["day"])
    columns = np.searchsorted(np.array(codes, dtype=int), data["code"])
    quotes = bars[rows, columns]
    before = np.rint(quotes["previous"] * 100).astype(np.int64)
    wide = np.isin(data["code"] // 1000, [688, 689]) | (data["code"] // 10000 == 30)
    width = np.where(wide, 20, np.where(quotes["risk"], 5, 10))
    up, down = data["up_limit"], data["down_limit"]
    paired = np.isfinite(up + down) & (before > 0)
    inconsistent = paired & ((np.rint(up*100) != (before * (100 + width) + 50) // 100)
                             | (np.rint(down*100) != (before * (100 - width) + 50) // 100))
    return dict(paired=int(paired.sum()), conflicts=int(inconsistent.sum()),
                noReference=int((before <= 0).sum()), risk=int(quotes["risk"].sum()))


def omissions(root, before, after, codes):
    # Do not pass the later membership list to the panel or to any scoring function.
    raw = archive.read_package(root / archive.FOLDER / "batches" / "20261225.zip")
    later, _, _, _ = market.decode(raw, "2026-12-25")

    def summarize(missing):
        return dict(codes=len(missing), days=sum(missing.values()), absentLater=len(set(missing) - set(later)),
                    appearedEarlier=len(set(missing) & set(codes)))

    return dict(before=summarize(before), after=summarize(after), roster=archive.fingerprint(raw))


def material(root):
    return spec.folder(root) / FOLDER


def identity(prior):
    return dict(version=FOLDER, prior=prior["digest"], supplemental=early_supplement.SHA256,
                revision=early_supplement.REVISION, aliases=ALIASES)


def check(row):
    stats, cross, changes = row["metrics"], row["overlap"], row["patch"]
    prices.check(row["codes"], stats, cross)
    if (cross["minimum"] < .995 or changes["opening"] or changes["close"] or
            stats["traded"] != changes["shared"] + changes["days"] or
            changes["days"] != sum(changes["members"].values()) or
            row["limits"]["paired"] < changes["days"] * .99 or
            row["limits"]["conflicts"] > changes["days"] * .01):
        raise ValueError("补充数据与主行情或价限不符，不能用于研究")


def metadata(root):
    item = prices.read_metadata(material(root), identity(prices.metadata(root)))
    check(item["result"])
    return item


def load(root):
    return prices.load_bars(material(root), metadata(root))


def corrected(root, days, prior, bars):
    labels = prior["result"]["codes"]
    additional, changes = early_supplement.supplement(root, days, labels, bars)
    raw, factors, exits = prices.sections(prices.local_files(root))
    combined = merge(raw, additional)
    codes, result, metrics = prices.panel(combined, factors, exits, days)
    bounds = limits(additional, days, codes, result)
    return codes, result, metrics, bounds, changes


def prepare(root, *, check_only=False):
    days = spec.sessions()
    prior, bars = prices.load(root)
    before, after = Counter(), Counter()
    baseline = prices.overlap(root, prior["result"]["codes"], bars, days, omissions=before)
    if baseline != prior["result"]["overlap"]:
        raise ValueError("早期价格对照依据发生变化")
    codes, revised, metrics, bounds, changes = corrected(root, days, prior, bars)
    cross = prices.overlap(root, codes, revised, days, aliases=ALIASES, omissions=after)
    audit = omissions(root, before, after, prior["result"]["codes"])
    print(metrics, bounds, cross, audit, flush=True)
    content = dict(codes=codes, metrics=metrics, overlap=cross, limits=bounds, patch=changes, omissions=audit)
    check(content)
    packed = gzip.compress(revised.tobytes(), compresslevel=3, mtime=0)
    content["proof"] = archive.fingerprint(packed)
    if check_only:
        previous, _ = load(root)
        if previous["result"] != content:
            raise ValueError("历史补充重算与初算不一致")
    else:
        archive.publish(material(root) / (content["proof"] + ".bin.gz"), packed)
        sealed.publish(material(root) / "report.json", identity(prior), datetime.now(archive.ZONE), content)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="按当日成交补充历史日线，复核原价、价限和重叠交易日")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    prepare(args.root, check_only=args.verify)
