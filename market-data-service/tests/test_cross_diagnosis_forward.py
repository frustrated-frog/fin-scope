import json
from datetime import date, datetime
from types import SimpleNamespace

import pytest
import test_cross_diagnosis_books as fixtures
from test_cross_opening import first_bar

from finscope_market_data.forecast.trading_calendar import next_session
from finscope_market_data.paper import cross_diagnosis_books as books
from finscope_market_data.paper import cross_diagnosis_forward as forward

experiment = fixtures.experiment

DAYS = ["2026-11-05"]
for _ in range(21):
    DAYS.append(str(next_session(date.fromisoformat(DAYS[-1]))))


def at(i, hour="15:00"):
    return DAYS[i] + "T" + hour + ":00+08:00"


def benchmark(missing=None):
    def quotes(symbol, end, count):
        return [
            SimpleNamespace(trade_date=d, close=100 + i, is_complete=True, volume=1)
            for i, d in enumerate(DAYS)
            if d <= end and d != missing
        ]

    return SimpleNamespace(daily_history_as_of=quotes)


@pytest.fixture
def pair(experiment):
    lab = experiment[0]
    job = books.register(lab, 46)
    with lab.db() as db:
        db.execute("UPDATE paper_job SET created='2026-11-04T17:00:00+08:00'")
        db.execute("UPDATE paper_version SET created='2026-11-04T18:00:00+08:00'")
        db.execute("UPDATE paper_account SET started='2026-11-04T18:01:00+08:00'")
        request = json.loads(db.execute("SELECT request FROM paper_job WHERE id=?", (job,)).fetchone()[0])
        result = json.loads(db.execute("SELECT result FROM paper_walk_result WHERE job=?", (job,)).fetchone()[0])
        row = next(iter(result["studies"].values()))
        row["revisionTest"]["basis"] = {"diagnosis": {"stage": "buy"}}
        db.execute("UPDATE paper_walk_result SET result=? WHERE job=?", (json.dumps(result), job))
        marker = request["diagnosisTrial"]
        yield db, job, row, marker


def populate(pair, *, identical=False, trigger=True, same_frame=True):
    db, _, row, _ = pair
    for leg in row["versions"]:
        key = leg["id"]
        peer = leg["control"]
        code = "600001" if identical or not peer else "600002"
        book = json.loads(db.execute("SELECT book FROM paper_account WHERE id=?", (key,)).fetchone()[0])
        for i in range(22):
            if i == 1:
                buy = {
                    "action": "成交",
                    "side": "BUY",
                    "quantity": 100,
                    "quantityRequested": 100,
                    "executionOpen": 10,
                    "price": 10,
                    "fee": 5,
                    "stampTax": 0,
                    "code": code,
                    "planAt": at(i, "09:30"),
                    "available": at(i, "09:30"),
                }
                point = {"at": at(i, "09:35"), "events": [buy]}
                db.execute("INSERT INTO paper_point VALUES (?,?,?)", (key, point["at"], json.dumps(point)))
            value = 1000 + i * (5 if code == "600001" else 10)
            cash = 8995 if i else 10000
            point = {
                "at": at(i),
                "events": [],
                "cash": cash,
                "holdings": {code: 100} if i else {},
                "positionValues": {code: value} if i else {},
                "equity": cash + (value if i else 0),
                "receivable": 0,
                "stale": ["invalid-later"] if i == 21 else [],
            }
            db.execute("INSERT INTO paper_point VALUES (?,?,?)", (key, point["at"], json.dumps(point)))
            if i < 20:
                trace = {
                    "target": DAYS[i + 1],
                    "frozen": at(i, "18:00"),
                    "orders": 1,
                    "codes": [code],
                    "frame": "original" if same_frame or peer else "drift",
                    "weights": code,
                    "checks": {"checked": 1, "hits": int(i == 0 and trigger), "missing": 0},
                }
                book["diagnosisTrial"]["days"][DAYS[i]] = trace
                db.execute(
                    """
                    INSERT INTO paper_cross_opening(day,account,frozen,codes,phase,missing,finished)
                    VALUES(?,?,?,?,'MATCHED','[]',?)""",
                    (DAYS[i + 1], key, trace["frozen"], json.dumps([code]), at(i + 1, "09:36")),
                )
                end = datetime.fromisoformat(at(i + 1, "09:35"))
                bar = first_bar(code).model_copy(update={"observed_at": end, "high": 10})
                forward.journal.record(db, code, end, end.replace(second=6), bar, [])
        db.execute("UPDATE paper_account SET book=? WHERE id=?", (json.dumps(book), key))


def read(pair, end=21, *, missing=None):
    db, job, study, marker = pair
    return forward.observe(db, benchmark(missing), job, study, marker, datetime.fromisoformat(at(end, "20:00")))


def test_first_uninvested_close_then_exactly_twenty_future_returns_never_rolls(pair):
    assert read(pair).get("days") == 0, read(pair)
    populate(pair)
    assert read(pair, 0)["end"] == DAYS[0]
    before = read(pair, 19)
    assert before["days"] == 19 and "test" not in before
    final = read(pair, 20)
    assert final["base"] == DAYS[0] and final["end"] == DAYS[20]
    assert final["test"] == {"metric": "NET", "met": False, "netGap": -100}
    assert final["total"]["strategy"]["fees"] == 5 and final["total"]["fillDays"] == 1
    assert final["checks"]["hits"] == 1 and final["total"]["benchmark"] == pytest.approx(0.2)
    assert read(pair, 21) == final


@pytest.mark.parametrize(
    "case",
    [
        "first",
        "calendar",
        "asymmetric",
        "source",
        "receipt_code",
        "wrong_bar",
        "late_bar",
        "missing_bar",
        "capacity",
        "price_band",
        "stamp_tax",
        "late_execution",
        "wrong_code",
        "missed",
        "late",
        "ledger",
        "frame",
        "before_hit",
        "control",
        "hash",
        "capital",
        "window",
        "benchmark",
    ],
)
def test_no_judgment_when_common_inputs_timing_or_books_cannot_be_certified(pair, case):
    db, _, study, marker = pair
    populate(pair, trigger=case != "before_hit", same_frame=case != "frame")
    if case in ("first", "calendar"):
        db.execute("DELETE FROM paper_point WHERE at=?", (at(0 if case == "first" else 10),))
    elif case == "asymmetric":
        db.execute("DELETE FROM paper_point WHERE at=? AND id=1", (at(3),))
    elif case == "source":
        db.execute("UPDATE paper_cross_opening SET missing='[1]'")
    elif case == "receipt_code":
        db.execute("UPDATE paper_cross_opening SET codes='[\"000001\"]'")
    elif case == "wrong_bar":
        db.execute("UPDATE paper_cross_open_quote SET bar=json_set(bar,'$.open',9.99)")
    elif case == "late_bar":
        db.execute("UPDATE paper_cross_open_quote SET recorded=day||'T09:36:01+08:00'")
    elif case == "missing_bar":
        db.execute("DELETE FROM paper_cross_open_quote WHERE day=?", (DAYS[13],))
    elif case == "capacity":
        db.execute("UPDATE paper_cross_open_quote SET bar=json_set(bar,'$.volume',1000)")
    elif case == "price_band":
        db.execute("UPDATE paper_cross_open_quote SET bar=json_set(bar,'$.high',11)")
    elif case == "stamp_tax":
        db.execute(
            "UPDATE paper_point SET point=json_set(point,'$.events[0].stampTax',1) WHERE at=?", (at(1, "09:35"),)
        )
    elif case == "late_execution":
        db.execute(
            "UPDATE paper_point SET at=?,point=json_set(point,'$.at',?) WHERE at=?",
            (at(1, "09:40"), at(1, "09:40"), at(1, "09:35")),
        )
    elif case == "wrong_code":
        db.execute(
            "UPDATE paper_account SET book=json_set(book, ?, '600003')",
            (f'$.diagnosisTrial.days."{DAYS[0]}".codes[0]',),
        )
    elif case == "late":
        db.execute("UPDATE paper_cross_opening SET finished=day||'T09:40:01+08:00'")
    elif case == "missed":
        db.execute("UPDATE paper_cross_opening SET phase='LATE_WRITE'")
    elif case == "ledger":
        db.execute(
            "UPDATE paper_point SET point=json_set(point,'$.cash',8994,'$.equity',9019) WHERE at=? AND id=1",
            (at(5),),
        )
    elif case == "control":
        db.execute("UPDATE paper_version SET spec=json_remove(spec,'$.rule.crossParentControl')")
    elif case == "hash":
        marker["childCode"] = "wrong"
    elif case == "capital":
        study["versions"][0]["capital"] += 1
    elif case == "window":
        marker["window"] = 1
    result = read(pair, missing=DAYS[6] if case == "benchmark" else None)
    assert "reason" in result and "test" not in result


@pytest.mark.parametrize("trigger", [True, False])
def test_same_fills_or_no_trigger_are_not_a_negative_or_positive_outcome(pair, trigger):
    populate(pair, identical=True, trigger=trigger)
    result = read(pair)
    assert set(result["test"]) == {"reason"}


def test_empty_targets_require_neither_quote_nor_fictitious_order(pair):
    db = pair[0]
    trace = {DAYS[0]: {"target": DAYS[1], "frozen": at(0, "19:00"), "codes": [], "orders": 0}}
    assert forward.opening(db, 1, trace, DAYS[0], DAYS[1], [])["codes"] == []
    with pytest.raises(ValueError, match="未计划"):
        forward.opening(db, 1, trace, DAYS[0], DAYS[1], [{"code": "600001"}])


def test_only_mature_negative_or_positive_results_feed_astra_and_no_historical_review_leaks(pair):
    db, job, _, _ = pair
    populate(pair)

    def feedback(i):
        return forward.feedback(db, benchmark(), datetime.fromisoformat(at(i, "20:00")))

    assert feedback(19) == feedback(20) == []
    (entry,) = feedback(21)
    assert entry["job"] == job and entry["parent"] == 46 and entry["netGap"] == -100 and entry["met"] is False
    assert not {"basis", "holdout", "review", "code", "development"}.intersection(entry)
    db.execute("UPDATE paper_cross_opening SET phase='LATE_WRITE'")
    assert feedback(21) == []
