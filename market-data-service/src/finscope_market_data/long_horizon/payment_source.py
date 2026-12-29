"""Freeze an independent pay-date source for the positive entitlements of the original 30 books."""
import argparse
from contextlib import closing
from datetime import datetime
from pathlib import Path
import sqlite3
import time

from ..overnight.automation_store import AutomationStore
from ..paper import cross_experiment_archive as sealed
from ..providers import baostock_payments as source, baostock_session as session
from . import archive, continuous_report as original, continuous_study, participation_archive as store

VERSION = "overnight-payments-v1"
KEY = dict(version=VERSION, plan="73ec33c3", origin=original.SOURCE)


def folder(root):
    return root / archive.FOLDER / VERSION


def universe(root):
    directory = continuous_study.folder(root)
    old = store.read_file(directory / "report.json", continuous_study.KEY)
    if not old or old["digest"] != original.SOURCE:
        raise ValueError("派息核验缺少原连续账户")
    events = set()
    for proof in old["result"]["proofs"].values():
        for book in store.unpack(directory, proof).values():
            events.update((e["day"], e["code"]) for e in book["orders"] if e.get("credited", 0) > 0)
    if len(events) != 510:
        raise ValueError("应收事件集合与原始研究不符")
    return sorted(events)


def key(day, code):
    return ("sh." if code.startswith("6") else "sz.") + code + "/" + day[:4]


def guard(root):
    file = root / "overnight-research.db"
    if file.is_file():
        now = datetime.now(archive.ZONE).replace(tzinfo=None)
        with closing(sqlite3.connect(file.absolute().as_uri() + "?mode=ro", uri=True)) as db:
            denied = AutomationStore.recent_failure(db, session.DENIED_ERROR, now)
        session.restore_cooldown(denied, now)
    session.check_access()


def acquire(root, identity, keys):
    data = {}
    retries = stalled = 0
    while len(data) < len(keys):
        offset = len(data)
        path = folder(root) / "progress" / f"{offset}.json"
        token = dict(identity, offset=offset)
        part = store.read_file(path, token)
        if part is None:
            guard(root)
            print(offset, "/", len(keys), "已核对，继续查询", flush=True)
            try:
                data.update(source.fetch(keys[offset:]))
            except source.InterruptedBatch as exc:
                if exc.completed:
                    store.finish(path, token, exc.completed, False)
                    data.update(exc.completed)
                stalled = 0 if exc.completed else stalled + 1
                if not exc.retryable or stalled > 2 or retries >= 12:
                    raise
                retries += 1
                time.sleep(2 ** (1 + stalled))
                continue
            break
        rows = part["result"]
        if not rows or list(rows) != keys[offset:offset + len(rows)]:
            raise ValueError("派息续传的证券年度不连续")
        data.update({k: source.checked(k, v) for k, v in rows.items()})
    return data


def read(root, *, collect=False):
    events = universe(root)
    keys = sorted({key(*e) for e in events})
    source.validate(keys)
    path = folder(root) / "dividends.json"
    identity = dict(KEY, scope=sealed.digest(events), source="BAOSTOCK_OPERATE")
    item = store.read_file(path, identity)
    if not item:
        if not collect:
            raise ValueError("派息来源尚未封存，离线复验不会自动联网")
        print(len(events), "个应收事件，合并为", len(keys), "个证券年度", flush=True)
        data = acquire(root, identity, keys)
        item = store.finish(path, identity, data, False)
    if item["result"].keys() != set(keys):
        raise ValueError("派息年度资料缺失")
    for group, rows in item["result"].items():
        source.checked(group, rows)
    return events, item


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="核验一次入金账户的独立派息资料")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--collect", action="store_true", help="仅资料尚未封存时查询公开派息日")
    args = cli.parse_args()
    selected, saved = read(args.root, collect=args.collect)
    print(saved["digest"], len(selected), "个事件", len(saved["result"]), "个证券年度",
          sum(map(len, saved["result"].values())), "条分配记录")
