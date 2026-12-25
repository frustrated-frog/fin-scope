"""Open the same account book concurrently during fresh installation and upgrade."""
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier
from types import SimpleNamespace

import pytest

from finscope_market_data.paper import lab as module


@pytest.mark.parametrize("legacy", [False, True])
def test_concurrent_open_checks_the_account_column_again_under_write_lock(tmp_path, monkeypatch, legacy):
    path = tmp_path / "paper.db"
    if legacy:
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""CREATE TABLE paper_account (
                id INTEGER PRIMARY KEY, started TEXT NOT NULL, book TEXT NOT NULL,
                revision INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL)""")
            db.execute("""INSERT INTO paper_account VALUES(1,'2026-12-07','{"cash":1200}',12,'已同步盘中行情')""")
    rendezvous = Barrier(2)

    class ConcurrentConnection(sqlite3.Connection):
        inspected = False

        def execute(self, sql, parameters=()):
            cursor = super().execute(sql, parameters)
            if sql == "PRAGMA table_info(paper_account)" and not self.inspected and not self.in_transaction:
                self.inspected = True
                rows = cursor.fetchall()
                # Both first reads must see exactly the same schema before either upgrade can run.
                rendezvous.wait(timeout=10)
                return rows
            return cursor

    def connect(*args, **kwargs):
        return sqlite3.connect(*args, factory=ConcurrentConnection, **kwargs)

    monkeypatch.setattr(module, "sqlite3", SimpleNamespace(connect=connect, Row=sqlite3.Row))

    def open_book():
        with module.PaperLab(path, lambda: None).db() as db:
            assert not db.in_transaction
            db.execute("BEGIN")
            columns = [r["name"] for r in db.execute("PRAGMA table_info(paper_account)")]
            assert columns.count("lifecycle") == 1
            return [tuple(r) for r in db.execute("SELECT book,revision,status,lifecycle FROM paper_account")]

    expected = [('{"cash":1200}', 12, "已同步盘中行情", "RUNNING")] if legacy else []
    with ThreadPoolExecutor(max_workers=2) as pool:
        workers = [pool.submit(open_book) for _ in range(2)]
        assert [w.result(timeout=20) for w in workers] == [expected, expected]


def test_existing_account_does_not_take_a_migration_lock_or_reset_lifecycle(tmp_path):
    lab = module.PaperLab(tmp_path / "paper.db", lambda: None)
    with lab.db() as db:
        db.execute("""INSERT INTO paper_account(id,started,book,revision,status,lifecycle)
                      VALUES(1,'2026-12-07','{}',42,'已暂停','PAUSED')""")
    with lab.db() as writer:
        writer.execute("BEGIN IMMEDIATE")
        with lab.db() as reader:
            assert not reader.in_transaction
            assert tuple(reader.execute("SELECT revision,lifecycle FROM paper_account").fetchone()) == (42, "PAUSED")
