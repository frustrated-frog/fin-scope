import json
import sqlite3
from contextlib import closing

import pytest

from finscope_market_data.industry_discovery import industry_snapshot, repricing
from finscope_market_data.research_archive import DB_NAME, SCHEMA


def test_only_valid_pairs_are_decomposed():
    assert repricing(None, None) == {}
    before = ('A', 10, 5, 1)
    for pe in (None, 0, -2, float('inf')):
        assert repricing(before, ('A', 12, pe, 2)) == {}
    change = repricing(before, ('A', 12, 6, 2))
    assert change == dict(capChange=20, peChange=20, earningsChange=0)
    assert repricing(before, ('A', 12, 4, 2))['earningsChange'] == pytest.approx(50)


def test_no_archive_no_creation(tmp_path):
    assert not industry_snapshot(tmp_path)['companies']
    assert not (tmp_path / DB_NAME).exists()


def test_paired_sector_cut_and_revisions(tmp_path):
    (tmp_path / "quant").mkdir()
    history = tmp_path / "quant/industry-membership-history.json"
    history.write_text(json.dumps([dict(industry='chips', codes=['A', 'B', 'C'], available_on='2024-01-01'),
                                   dict(industry='other', codes=['C'], available_on='2024-01-01'),
                                   dict(industry='other', codes=['A'], available_on='2035-01-01')]))
    with closing(sqlite3.connect(tmp_path / DB_NAME)) as db:
        db.executescript(SCHEMA)
        assert not industry_snapshot(tmp_path)['companies']
        for i in range(1, 22):
            day = f'2024-11-{i:02}'
            db.execute("INSERT INTO partition_log VALUES('valuation',?,?,3)", (day, day))
            for code in "ABC":
                db.execute("INSERT INTO valuation VALUES(?,?,?, ?,10,1)", (day, code, code, i))
        for period, codes in [('2024-03-31', 'AB'), ('2024-06-30', 'AB'), ('2024-09-30', 'A')]:
            for code in codes:
                db.execute("INSERT INTO filing VALUES(?,?,?, ?,?,?, .05,.03,.09)",
                           (period, code, code, period, period, period + 'T23:59:59'))
        db.execute("INSERT INTO filing VALUES('2024-06-30','A','A','2024-11-22','2024-11-22','2024-11-22',1,1,1)")
        db.commit()
    data = industry_snapshot(tmp_path)
    assert data == industry_snapshot(tmp_path)
    assert data['interval'] == 20
    assert data['base'] == '2024-11-01' and data['day'] == '2024-11-21'
    assert data['quarter'] == '2024-06-30' and data['prior'] == '2024-03-31'
    assert [r['code'] for r in data['companies']] == ['A', 'B']
    assert data['companies'][0]['profit'] == 9
    assert data['companies'][0]['earningsChange'] == 2000
