"""Check the timing appendix without changing the archived study or exposing raw orders."""
from collections import Counter
import gzip
from io import BytesIO
import json
from math import isclose, isfinite
import zlib

from ..paper import cross_experiment_archive as sealed
from . import income_protocol as spec, income_timing as timing, protocol, quality_archive, quality_attribution

# 国海证券 2020-07 配股发行结果公告, pages 1 and 3. No subscription or credit assumed.
NOTICE = "https://file.finance.sina.com.cn/211.154.219.97%3A9494/MRGG/CNSESZ_STOCK/2020/2020-1/2020-01-14/5860582.PDF"


def rights(orders):
    trades = [event for event in orders if event["code"] == "000750"]
    if len(trades) != 4:
        return False
    buy, failed, action, sell = trades
    shares, rights_shares = 4_215_541_972, 1_228_983_542
    reference = round((526 * shares + 325 * rights_shares) / (shares + rights_shares))
    return (buy["kind"] == "BUY" and failed["kind"] == sell["kind"] == "SELL"
            and buy["filled"] == failed["planned"] == sell["filled"] == 2500
            and buy["day"] <= "2020-01-03" < failed["day"] < "2020-01-14" < sell["day"]
            and not failed["opening"] and not failed["gross"] and not failed["fee"]
            and failed["signal"] == "2019-12-31" and sell["signal"] == "2020-01-23"
            and not failed["filled"] and failed["reason"] == "NO_OPEN"
            and action == dict(code="000750", day="2020-01-14", kind="UNEXPLAINED", prior=5.26,
                               reference=reference / 100, credited=0., bonus=0))


def explained(raw, accounts):
    if not any(v["unresolved"] for v in accounts.values()):
        return 0
    try:
        with gzip.GzipFile(fileobj=BytesIO(raw)) as stream:
            data = stream.read(16 * 1024**2 + 1)
    except (OSError, EOFError, zlib.error) as error:
        raise ValueError("开盘权益账本无法读取") from error
    if len(data) > 16 * 1024**2:
        raise ValueError("开盘权益复核账本超出大小限制")
    books = json.loads(data)
    return sum(item["unresolved"] == 1 and rights(books[key]["orders"]) for key, item in accounts.items())


def check_attribution(effect, summary, dates):
    left, right = (summary[k]["full"]["net"] for k in ("cost1_day1", "cost1_day2"))
    full, years = effect["full"], effect["annual"]
    if (set(years) != {d[:4] for d in dates[1:]} or not isclose(full["net"], left - right, abs_tol=1e-9)
            or any(not isclose(sum(a[k] for k in quality_attribution.GROUPS), a["net"], abs_tol=1e-9)
                   for a in [full, *years.values()])
            or any(not isclose(sum(y[k] for y in years.values()), full[k], abs_tol=1e-9)
                   for k in ("net", *quality_attribution.GROUPS))):
        raise ValueError("开盘时点年度差额未还原账户收益差")
    codes = set()
    for side, sign in (("positive", 1), ("negative", -1)):
        change = float("inf")
        for row in effect[side]:
            code, amount = row["code"], row["pnl"]
            if (len(code) != 6 or not code.isdigit() or code in codes or row["at"] not in dates[1:]
                    or not 0 < sign * amount <= change or not isfinite(amount)
                    or not isclose(row["contribution"], amount / protocol.CAPITAL, abs_tol=1e-9)):
                raise ValueError("开盘时点个股贡献不符")
            codes.add(code)
            change = sign * amount


def part(root, name, original, data):
    rows, trials, counts = original["launches"], data["trials"], data["checks"]
    totals, reviewed = Counter(), 0
    for row, trial in zip(rows, trials, strict=True):
        group = trial["accounts"]
        if trial["source"] != row["proof"] or set(group) != set(timing.GRID):
            raise ValueError("开盘时点与原起点账本或交易情景不符")
        raw = quality_archive.proof_bytes(timing.folder(root), trial["proof"])
        for key, account in group.items():
            if (not -1 <= account["drawdown"] <= 0 or not isfinite(account["net"]) or account["net"] <= -1
                    or not isfinite(account["costRate"]) or account["costRate"] < 0 or not 0 <= account["exposure"] <= 1
                    or any(type(account[k]) is not int or account[k] < 0
                           for k in ("fills", "basisGaps", "unresolved", "pending"))
                    or account["unresolved"] > account["pending"]):
                raise ValueError("开盘时点账户指标无效")
            if key in timing.CONTROLS:
                control = row["accounts"][spec.PRIMARY][timing.CONTROLS[key]]
                if account != dict(control, unresolved=account["unresolved"]):
                    raise ValueError("开盘时点与原账户对照不同")
                totals.update(controls=1)
            totals.update(accounts=1, accountDays=row["days"], fills=account["fills"])
        reviewed += explained(raw, group)
    summary = timing.summarize(name, rows, trials)
    if (summary != data["summary"] or counts["priceChecks"] != counts["fills"]
            or any(counts[k] != v for k, v in totals.items())):
        raise ValueError("开盘时点汇总或成交核对数量不一致")
    check_attribution(data["attribution"], summary, original["dates"])
    return dict(summary=summary, checks=counts, attribution=data["attribution"], explained=reviewed)


def read(root, current):
    path = timing.folder(root) / "report.json"
    if not path.exists() and not path.is_symlink():
        return None
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 2 * 1024**2:
        raise ValueError("开盘压力档案无效")
    item = sealed.read(path, timing.identity(current))
    if not item or set(item["result"]) != set(spec.SPANS):
        raise ValueError("开盘压力区间不完整")
    parts = {name: part(root, name, current["parts"][name], value) for name, value in item["result"].items()}
    return dict(parts=parts, digest=item["digest"], study=current["digest"], notice=NOTICE)
