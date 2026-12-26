"""Issuer notices identified in the sealed study, with separate effective and resumption dates."""
from dataclasses import replace
from math import isclose

from .cash_notices import Notice, corrected

# Gross entitlement per share. Never infer a cash credit from a rounded price or a marker.
CASH = (
    Notice("600832", "东方明珠", "2013-08-13", "2013-08-16", "2013-08-19", None, .18, .18,
           "https://epaper.stcn.com/paper/zqsb/html/2013-08/13/content_493942.htm"),
    Notice("000748", "长城信息", "2014-05-16", "2014-05-22", "2014-05-23", None, .07, .07,
           "https://pdf.dfcfw.com/pdf/H2_AN201405150005817584_1.pdf"),
    Notice("000780", "平庄能源", "2015-06-25", "2015-06-30", "2015-07-01", None, .01, .01,
           "https://epaper.stcn.com/paper/zqsb/html/2015-06/25/content_704433.htm"),
    Notice("600837", "海通证券", "2016-07-07", "2016-07-14", "2016-07-15", None, .45, .45,
           "https://finance.sina.com.cn/roll/2016-07-07/doc-ifxtwitr1626416.shtml"),
    Notice("600837", "海通证券", "2017-07-20", "2017-07-26", "2017-07-27", None, .22, .22,
           "https://pdf.dfcfw.com/pdf/H2_AN201707190729502105_1.pdf"),
    Notice("601318", "中国平安", "2018-05-31", "2018-06-06", "2018-06-07", 1., 1.20, 1.20,
           "https://static.cninfo.com.cn/finalpage/2018-05-31/1205017466.PDF"),
    Notice("300495", "美尚生态", "2019-07-04", "2019-07-11", "2019-07-12", None, .10, .10,
           "https://pdf.dfcfw.com/pdf/H2_AN201907031337191223_1.pdf"),
    Notice("600068", "葛洲坝", "2021-05-14", "2021-05-20", "2021-05-21", None, .073, .073,
           "https://static.cninfo.com.cn/finalpage/2021-05-14/1209969713.PDF"),
    Notice("601989", "中国重工", "2022-08-16", "2022-08-22", "2022-08-23", None, .003, .003,
           "https://pdf.dfcfw.com/pdf/H2_AN202208151577233331_1.pdf"),
    Notice("000627", "天茂集团", "2023-05-24", "2023-05-29", "2023-05-30", None, .11, .11,
           "https://epaper.stcn.com/con/202305/24/content_2485117.html"),
)
HALTED = (
    dict(code="600547", notice="2013-06-21", record="2013-06-28", ex="2013-07-01", cash=.16, shares=0.,
         original=.16, url="https://pdf.dfcfw.com/pdf/H2_AN201306200003422746_1.pdf"),
    dict(code="000836", notice="2016-02-19", record="2016-02-24", ex="2016-02-25", cash=0., shares=2.,
         original=None, url="https://pdf.dfcfw.com/pdf/H2_AN201602180013531988_1.pdf"),
    dict(code="601088", notice="2017-07-03", record="2017-07-07", ex="2017-07-10", cash=2.97, shares=0.,
         original=.46, url="https://static.cninfo.com.cn/finalpage/2017-07-03/1203675941.PDF"),
)
# Kept outside the action table. Only used in an independent audit after replay.
RESUMPTIONS = {"600547": ("2013-07-01", 32.13), "000836": ("2016-06-20", 23.09),
               "601088": ("2017-09-01", 22.29)}
RIGHTS = {("2013-07-01", "600436"): (13682, 12382), ("2013-09-05", "600036"): (1066, 1046),
          ("2013-12-24", "600160"): (633, 585), ("2015-04-17", "002132"): (1018, 872)}


def during_halt(tape, item):
    code, record, ex, previous = (item[k] for k in ("code", "record", "ex", "original"))
    key = ex, code
    i, j = tape.days.index(ex), tape.codes.index(code)
    prior = tape.actions.get(key, [])
    if (i == 0 or tape.days[i-1] != record or not item["notice"] <= record < ex
            or tape.bars[i-1, j]["close"] or tape.bars[i-1, j]["volume"] or tape.bars[i-1, j]["exit"]
            or not item["url"].startswith("https://") or min(item["cash"], item["shares"]) < 0
            or bool(item["cash"]) == bool(item["shares"])):
        raise ValueError(f"{key} 停牌分配条件不符")
    if previous is None:
        if prior:
            raise ValueError(f"{key} 已有分配，不能重复转增")
    elif (len(prior) != 1 or not prior[0]["verified"] or prior[0]["shares"]
          or not isclose(prior[0]["cash"], previous, abs_tol=1e-8)
          or any(prior[0][k] != item[k] for k in ("record", "ex", "notice", "code"))):
        raise ValueError(f"{key} 停牌分红与原始归档不符")
    return key, [dict(verified=True, **{k: item[k] for k in ("code", "record", "ex", "notice", "cash", "shares")})]


def apply(tape):
    active = [v for v in CASH if tape.days[0] <= v.ex <= tape.days[-1]]
    halted = [v for v in HALTED if tape.days[0] <= v["ex"] <= tape.days[-1]]
    actions = corrected(tape, active).actions
    for item in halted:
        key, terms = during_halt(tape, item)
        actions[key] = terms
    sources = dict(tape.sources, incomeCash=[vars(v).copy() for v in active], incomeHalts=halted)
    return replace(tape, actions=actions, sources=sources)


def verify_resumptions(tape):
    for item in HALTED:
        code = item["code"]
        resumed, previous = RESUMPTIONS[code]
        i, j = tape.days.index(item["ex"]), tape.codes.index(code)
        quote = tape.bars[:, j]
        last = next(k for k in range(i - 1, -1, -1) if quote[k]["close"] > 0)
        first = next(k for k in range(i, len(tape.days)) if quote[k]["close"] > 0)
        expected = (previous - item["cash"]) / (1 + item["shares"])
        if (tape.days[first] != resumed or quote[last]["close"] != previous
                or abs(quote[first]["previous"] - expected) > .005001
                or quote["volume"][last+1:first].any() or quote["exit"][last+1:first].any()):
            raise ValueError(f"{code} 停复牌路径与实际分配不符")
