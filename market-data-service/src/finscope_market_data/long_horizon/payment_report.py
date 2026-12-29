"""Verified dividend availability and continuous returns. No new factors, calibration or fitted parameters."""
import argparse
from collections import Counter
from math import isclose
from pathlib import Path

from . import continuous_report, participation_archive as store, payment_source as inputs, payment_study, verify

SOURCE = "a342ec04b3674d5e099cfb500b6f15afaf041051c0634d673a7f9997c98c77b5"
KEY = dict(version=inputs.VERSION, study=SOURCE, plan=inputs.KEY["plan"], family=3)


def coverage(evidence, days):
    counts = Counter()
    unique = set()
    later = 0
    for ex, code, reason, pay in evidence:
        if (ex not in days or (ex, code) in unique or (reason == "confirmed") != (pay is not None)
                or pay is not None and (pay < ex or pay not in days)):
            raise ValueError("派息资料重复或日期错误")
        unique.add((ex, code))
        counts[reason] += 1
        later += int(pay is not None and pay > ex)
    if not counts["confirmed"]:
        raise ValueError("没有已核对的派发日")
    return dict(events=len(unique), confirmed=counts["confirmed"], later=later, reasons=dict(counts))


def summarize(directory, raw):
    scope = coverage(raw["evidence"], set(raw["dates"][1:]))
    if scope["events"] != 510:
        raise ValueError("独立核验范围发生改变")
    value = continuous_report.summarize(directory, raw)
    total = count = 0
    for group in value["metrics"].values():
        for m in group.values():
            del m["reset"]  # The segmented accounts do not have this settlement policy.
            if (not 0 <= m["confirmed"] <= m["credits"] - m["newEvents"] or m["settled"] < 0
                    or not 0 <= m["changed"] <= 167 or m["newEvents"] < 0
                    or not isclose(m["equity"], (1 + m["net"]) * m["capital"], abs_tol=1e-6)):
                raise ValueError("再投资账户的股息笔数或权益有误")
            total += verify.cents(m["settled"])
            count += m["confirmed"]
    if total != raw["checks"]["settledCents"] or count != raw["checks"]["payments"]:
        raise ValueError("已派股息合计不一致")
    return dict(value, payments=scope)


def run(root, *, check_only=False):
    directory = inputs.folder(root)
    saved = store.read_file(directory / "report.json", payment_study.KEY)
    if not saved or saved["digest"] != SOURCE:
        raise ValueError("再投资账户与原始账本不匹配")
    value = summarize(directory, saved["result"])
    item = store.finish(directory / "summary.json", KEY, value, check_only)
    print(item["digest"], value["payments"])
    for key, group in value["metrics"].items():
        m = group["base"]
        print(key, *(round(m[k] * 100, 2) for k in ("net", "annualized", "drawdown")),
              m["settled"], m["receivable"], m["changed"], value["windows"][key][0]["goals"])
    return item


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="核对再投资的派发记录、应收和持有收益")
    cli.add_argument("--root", type=Path, default=Path("data"))
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.root, check_only=args.verify)
