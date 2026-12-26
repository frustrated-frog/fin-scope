"""Pre-2018 market panel. Only this import command requires DuckDB."""
import argparse
from datetime import date, datetime
import gzip
from pathlib import Path
import re
from zipfile import ZipFile

import numpy as np

from ..paper import cross_experiment_archive as sealed
from . import archive, early_prices, early_repair, early_review, early_supplement, market
from . import income_protocol as spec, income_sources


def folder(root):
    return spec.folder(root) / "prices-v1"


def identity():
    return dict(version="income-prices-v1", primary=early_prices.FILES, supplement=early_supplement.SHA256,
                first=spec.FIRST, last=spec.LAST)


def check(row):
    codes, days = row["codes"], row["days"]
    stats, cross = row["metrics"], row["cross"]
    if (not 3000 <= len(codes) <= 5000 or codes != sorted(set(codes)) or
            any(not re.fullmatch(r"[036]\d{5}", c) for c in codes) or days[0] != spec.FIRST or days[-1] != spec.LAST
            or len(days) != sum(spec.ANNUAL) or days != sorted(set(days)) or stats["minActive"] < 500
            or cross["shared"] + cross["days"] != stats["traded"] or cross["opening"] or cross["close"]
            or not re.fullmatch(r"[a-f0-9]{64}", row["proof"])):
        raise ValueError("早期日线与交易日、补充来源或主价格不一致")


def metadata(root):
    path = folder(root) / "report.json"
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 512 * 1024:
        raise ValueError("缺少早期原价归档")
    item = sealed.read(path, identity())
    check(item["result"])
    return item


def load(root):
    item = metadata(root)
    return early_prices.load_bars(folder(root), item, sessions=len(item["result"]["days"]))


def panel(root, days):
    raw, factors, exits = early_prices.sections(early_prices.local_files(root), first=date.fromisoformat(spec.FIRST),
                                                 last=date.fromisoformat(spec.LAST))
    codes, bars, stats = early_prices.panel(raw, factors, exits, days)
    with ZipFile(early_supplement.verified_file(root)) as package:
        extra, cross = early_supplement.additions(package, days, codes, bars, require_missing=False)
    if extra:
        codes, bars, stats = early_prices.panel(early_repair.merge(raw, extra), factors, exits, days)
    print(stats, {k: v for k, v in cross.items() if k != "members"}, flush=True)
    return codes, bars, stats, cross


def prepare(root, *, check_only=False):
    days = income_sources.sessions(root)
    data, evidence = income_sources.load(root, days)
    codes, bars, metrics, cross = panel(root, days)
    index = np.array([data["reference", "000300"][day] for day in days])
    tape = market.Tape(tuple(days), tuple(codes), bars, index, index, {}, {}, {})
    corrected, bounds = early_review.corrected(root, tape)
    print(bounds["active"], bounds["paired"], len(bounds["differences"]), flush=True)
    del bars, tape
    raw = gzip.compress(corrected.bars.tobytes(), compresslevel=3, mtime=0)
    result = dict(codes=codes, days=days, metrics=metrics, cross=cross, limits=bounds,
                  sources=evidence, proof=archive.fingerprint(raw))
    check(result)
    if check_only:
        saved, _ = load(root)
        if saved["result"] != result:
            raise ValueError("早期原价重算发生变化")
    else:
        archive.publish(folder(root) / (result["proof"] + ".bin.gz"), raw)
        sealed.publish(folder(root) / "report.json", identity(), datetime.now(archive.ZONE), result)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="核对 2010 至 2017 年沪深日线和交易价限")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    prepare(args.root, check_only=args.verify)
