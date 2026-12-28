"""Apply issuer terms to a copy of the execution tape only. Signals keep the original inputs."""
from dataclasses import replace

from . import cash_notices, market

CASH = cash_notices.Notice("603259", "药明康德", "2025-05-15", "2025-05-20", "2025-05-21",
                           .98169, 1.33169, 1.33017,
                           "https://static.cninfo.com.cn/finalpage/2025-05-15/1223543249.PDF")
SWAP = market.StockExchange("601198", "601995", "2026-10-16", "2026-10-27", "2026-10-29", 4376, 10000, False)
LAST = "2026-09-14"
DELIST = "2026-10-19"
SOURCES = (
    "https://static.cninfo.com.cn/finalpage/2026-10-15/1225604706.PDF",
    "https://static.cninfo.com.cn/finalpage/2026-10-16/1225606336.PDF",
    "https://static.cninfo.com.cn/finalpage/2026-10-27/1225627349.PDF",
)
MODES = ("whole", "extra")


def cash_terms(tape):
    key = CASH.ex, CASH.code
    rows = tape.actions.get(key, [])
    if (len(rows) != 1 or not rows[0].get("verified") or rows[0].get("period") != "2024-12-31"
            or any(rows[0].get(k) != getattr(CASH, k) for k in ("notice", "record", "ex", "code"))):
        raise ValueError("药明康德原始年度分配记录不符")
    index, column = tape.days.index(CASH.ex), tape.codes.index(CASH.code)
    series = tape.bars[:, column]
    if (series[index-1]["close"] != 62.66 or series[index]["previous"] != 61.33
            or not series[index]["ex"] or min(series[index-1]["volume"], series[index]["volume"]) <= 0):
        raise ValueError("药明康德除息日前后行情不符")
    return cash_notices.corrected(tape, (CASH,)).actions


def check_halt(tape):
    last, record, gone, listed = (tape.days.index(d) for d in (LAST, SWAP.record, DELIST, SWAP.listing))
    old = tape.bars[:, tape.codes.index(SWAP.source)]
    new = tape.bars[:, tape.codes.index(SWAP.target)]
    halted = old[last+1:gone]
    if (not last < record == gone-1 < listed or old[last]["close"] != 13.06 or old[last]["volume"] <= 0
            or any(halted[k].any() for k in ("volume", "opening", "exit", "ex"))
            or not (halted["close"] == 13.06).all()
            or any(old[k][gone:].any() for k in ("previous", "opening", "close", "volume", "exit", "ex"))
            or new[listed]["volume"] <= 0 or new[listed]["close"] <= 0 or new[listed]["exit"]
            or any((code == SWAP.source and day > LAST) or (code == SWAP.target and day == SWAP.listing)
                   for day, code in tape.actions)):
        raise ValueError("东兴证券停牌、摘牌或中金公司上市行情与公告不符")


def apply(tape, mode):
    if mode not in MODES or tape.exchanges or "restrictions" in tape.sources:
        raise ValueError("未知或重复的换股口径")
    source = {}
    actions = tape.actions
    exchanges = ()
    if CASH.ex <= tape.days[-1]:
        actions = cash_terms(tape)
        source["cash"] = vars(CASH).copy()
    if SWAP.listing <= tape.days[-1]:
        check_halt(tape)
        terms = replace(SWAP, extra=mode == "extra")
        exchanges = (terms,)
        source.update(stock=vars(terms).copy(), sources=list(SOURCES), last=LAST, delist=DELIST)
    return replace(tape, actions=actions, exchanges=exchanges, sources=dict(tape.sources, restrictions=source))
