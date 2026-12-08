"""Matched replays of existing strategies. Outputs stay outside the live ledger."""
from argparse import ArgumentParser
from collections import defaultdict, deque
from contextlib import closing
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import sqlite3
from statistics import fmean
from types import SimpleNamespace

from . import cross_daily_execution, cross_screen, momentum_observed, quality_attribution, quality_roe_study
from . import reversal_exit_study, ridge_signal_study, signal_studies, tail_model
from .alpha_daily import get, save
from .alpha_trials import START, END, Panel
from .cross_panel import CrossPanel
from .cross_protocol import CrossProgram
from .python_runtime import PythonStrategy
from ..snapshot_store import SnapshotStore
from .engine import Rule, SHANGHAI, advance, new_book
from .lab import PaperLab
from .performance import report
from .research import simulate
from .reversal_comparison import FrozenTape, Sessions


def version(db, ident):
    row = db.execute("SELECT spec,history FROM paper_version WHERE id=?", (ident,)).fetchone()
    if not row:
        raise ValueError(f"缺少原策略 #{ident}")
    return tuple(map(json.loads, row))


def measured_panel(db, codes, warmup, end):
    return {code: [
        SimpleNamespace(observed_at=datetime.fromisoformat(at).replace(tzinfo=SHANGHAI),
                        open=o, high=h, low=l, close=c, volume=v, amount=a)
        for at, o, h, l, c, v, a in db.execute("""SELECT at,open,high,low,close,volume,amount
            FROM paper_measured_bar WHERE code=? AND at BETWEEN ? AND ? ORDER BY at""",
                                              (code, warmup, end + "T15:00:00"))
    ] for code in codes}


def exit_policy(mode, rule):
    def decide(code, value, scores, book, histories, at):
        original = "得分降至退出阈值"
        if mode == "趋势持有":
            history = histories[code]
            return original if len(history) < 13 or history[-1].close <= history[-13].close else None
        if mode == "择优换仓":
            higher = [v for c, v in scores.items() if c not in book["positions"] and v is not None
                      and v >= rule.entry and v - value >= rule.entry - rule.exit]
            return "原退出信号且有明显更强的候选" if higher else None
        return original
    return decide


def momentum(db, first, end, *, root=None):
    spec, _ = version(db, 1)
    rule = Rule.model_validate(spec["rule"])
    warm = str(date.fromisoformat(first) - timedelta(days=7))
    panel = measured_panel(db, spec["codes"], warm, end)
    coverage = {c: len(bars) for c, bars in panel.items()}
    ordered = list(PaperLab.frames(panel, datetime.fromisoformat(end + "T15:00:00").replace(tzinfo=SHANGHAI)))
    arms = {}
    for label in ("原规则", "最短持有", "趋势持有", "择优换仓"):
        book = new_book(spec["capital"])
        candidate = rule.model_copy(update={"minimumHoldSessions": 2}) if label == "最短持有" else rule
        curve = []
        for at, histories in ordered:
            if str(at.date()) < first:
                continue
            point = advance(book, candidate, histories, at, at+timedelta(seconds=3), spec["capital"],
                            classic_exit=exit_policy(label, rule))
            curve.append(point)
        if not curve:
            raise ValueError("原股票池缺少共同的五分钟行情")
        model = report(curve, spec["capital"], book["fees"])
        arms[label] = dict(net=book["equity"]/spec["capital"]-1, fees=book["fees"], fills=book["fills"],
                           holdings=len(book["positions"]), performance=model)
    return dict(start=curve[0]["at"], end=curve[-1]["at"], stocks=len(panel), points=len(curve), coverage=coverage,
                poolBenchmark=curve[-1]["benchmark"]/spec["capital"]-1, arms=arms,
                observed=momentum_observed.study(db, panel, rule, spec["capital"], first, end,
                                                replacement=exit_policy("择优换仓", rule), archive_root=root))


def examine_ridge(db, root, *, signals_only=False):
    spec, history = version(db, 3)
    lab = PaperLab(root/"paper-trading.db", lambda: None)
    model, split = history["model"], history["validationStart"]
    joined = {r["code"]: r["joined"] for r in history["members"]}
    archives = history["researchSnapshots"]
    labels = {"原毛收益": {}, "同开盘扣费": {"net_budget": spec["capital"]*.32, "include_execution": True},
              "延至十点扣费": {"net_budget": spec["capital"]*.32, "exit_label": "10:05"}}
    training = {k: [] for k in labels}
    matched_gross, executable, relaxed_development = [], [], []
    for i, digest in enumerate(archives):
        panel = lab.jobs.read_panel(digest)
        if i == 0:
            traded = panel
        for code, bars in panel.items():
            development = [b for b in bars if str(b.observed_at.date()) < split]
            batch = {label: tail_model.samples(code, development, joined[code], **options) for label, options in labels.items()}
            relaxed_development.extend(tail_model.samples(code, development, joined[code], net_budget=spec["capital"]*.32,
                                                         include_execution=True, allow_blocked_exit=True))
            gross = {r["signalDate"]: r for r in batch["原毛收益"]}
            for net in batch["同开盘扣费"]:
                fill = net.pop("execution")
                if fill is None:
                    raise ValueError("历史可配对样本的买入无法按当时容量复现")
                matched_gross.append(gross[net["signalDate"]])
                executable.append((dict(net, target=fill["target"]), fill))
            for label, rows in batch.items():
                training[label].extend(rows)
    training["同样本毛收益"] = matched_gross
    training["买入独立定量扣费"] = [row for row, _ in executable]
    fits = {"原毛收益": model}
    rebuild = tail_model.train(training["原毛收益"], split, alpha=model["alpha"], formulas=model["formulas"])
    for label, rows in training.items():
        if label != "原毛收益":
            fits[label] = tail_model.train(rows, split, alpha=model["alpha"], formulas=model["formulas"])
    evidence = ridge_signal_study.evidence(traded, joined, split, spec["capital"]*.32,
        {k: fits[k] for k in ("原毛收益", "同样本毛收益", "同开盘扣费", "买入独立定量扣费")}, relaxed_development)
    if signals_only:
        return dict(start=split, end=history["lastDay"], rankEvidence=evidence)
    variants = {"原毛收益": (model, None, spec["rule"]["code"]),
                "原预测覆盖往返成本": (model, None, ridge_signal_study.after_costs(spec["rule"]["code"])),
                "同开盘扣费": (fits["同开盘扣费"], None, None),
                "原评分延至十点": (model, "09:55", None),
                "延至十点扣费": (fits["延至十点扣费"], "09:55", None),
                "同样本毛收益": (fits["同样本毛收益"], None, None),
                "买入独立定量扣费": (fits["买入独立定量扣费"], None, None)}
    arms = {}
    for label, (fit, cutoff, fixed) in variants.items():
        baseline = dict(history["baselineRule"])
        if cutoff:
            baseline["code"] = tail_model.source(model, equal=True, earliest_exit=cutoff)
        result = simulate(traded, SimpleNamespace(code=fixed or tail_model.source(fit, earliest_exit=cutoff)),
                          spec["rule"]["image"], spec["capital"], baseline, validation_start=split)
        arms[label] = {k: result[k] for k in ("validationReturn", "validationBenchmark", "controlReturn", "fills", "fees",
                                            "controlFills", "controlFees", "lastDay")}
        arms[label].update(firstDay=result["validationStart"], days=len({p["at"][:10] for p in result["curve"]}),
                           trainingSamples=fit["samples"])
    return dict(start=split, end=history["lastDay"], reproducedTrainingHash=rebuild["sampleHash"] == model["sampleHash"],
                reproduction=dict(frozenReturn=history["validationReturn"], replayReturn=arms["原毛收益"]["validationReturn"]),
                matchedSample=dict(rows=fits["同样本毛收益"]["samples"],
                                   partialExitRows=sum(fill["unsold"] > 0 for row, fill in executable if row["exitDate"] < split)),
                arms=arms, rankEvidence=evidence)


def reversal(root):
    ledger = get(root/"reversal-order-replay.json")["检验V1"]
    comparison = get(root/"reversal-comparison.json")["batches"]
    base = next(s for s in comparison if s["version"] == "V1" and s["phase"] == "检验")
    panel = Panel(root, END)
    sessions = Sessions(root)
    tape = FrozenTape(root, sessions, panel.days[panel.days.index(START)-1], END)
    filled = [e for e in ledger if e["action"] == "成交"]
    lots = defaultdict(deque)
    rows = []
    for event in filled:
        code, size = event["code"], event["quantity"]
        if event["side"] == "BUY":
            lots[code].append([size, event])
            continue
        while size and lots[code]:
            quantity, buy = lots[code][0]
            matched = min(size, quantity)
            pnl = matched*(event["price"]-buy["price"]-buy["fee"]/buy["quantity"]-event["fee"]/event["quantity"])
            entered = buy["available"][:10]
            first_ten = next((bar[4] for bar in sessions.days(code).get(entered, []) if bar[0] == "10:00"), None)
            opening = buy.get("executionOpen")
            early = first_ten / opening - 1 if first_ten and opening else None
            rows.append(dict(code=code, industry=buy["sector"], entry=entered, exit=event["available"][:10],
                             pnl=pnl, quantity=matched, openToTen=early))
            size -= matched
            if matched == quantity:
                lots[code].popleft()
            else:
                lots[code][0][0] -= matched
        if size:
            raise ValueError("A06 卖出数量超过同区间历史买入数量")
    marks = []
    for code, pending in lots.items():
        for size, buy in pending:
            closing_price = tape.close(code, END)
            if closing_price is None:
                raise ValueError(f"A06 期末持仓 {code} 缺未复权收盘")
            marks.append(dict(code=code, industry=buy["sector"], entry=buy["available"][:10],
                              pnl=size*(closing_price-buy["price"]-buy["fee"]/buy["quantity"])))
    def group(key):
        totals = defaultdict(float)
        for row in rows + marks:
            totals[row[key]] += row["pnl"]
        return sorted(totals.items(), key=lambda kv: -kv[1])
    timing = {}
    for name, batch in (("盈利", [r for r in rows if r["pnl"] > 0]),
                        ("亏损", [r for r in rows if r["pnl"] < 0])):
        early = [r["openToTen"] for r in batch if r["openToTen"] is not None]
        timing[name] = dict(pairs=len(batch), withQuotes=len(early), meanOpenToTen=fmean(early) if early else None)
    return dict(start=base["start"], end=base["end"], fills=len(filled), net=base["net"],
                open=marks, closed=rows, earlyTiming=timing,
                netReconcile=round(sum(x["pnl"] for x in rows+marks) - base["net"]*base["capital"], 2),
                byCode=group("code"), byIndustry=group("industry"), byEntry=group("entry"), timing=base["timing"],
                wins=sum(r["pnl"] > 0 for r in rows), losses=sum(r["pnl"] < 0 for r in rows),
                morningExits=reversal_exit_study.study(root, panel, tape, sessions, END))


def quality_source(code, quality_score):
    marker = "0 if ctx['control'] else (roe[c]+growth[c])/2"
    if code.count(marker) != 1:
        raise ValueError("原质量合成行已改变，无法验证单一因子替换")
    return code.replace(marker, "0 if ctx['control'] else " + quality_score)


def quality(db, root, *, roe_only=False):
    archived = db.execute("""SELECT p.request,w.result FROM paper_job p JOIN paper_walk_result w ON p.id=w.job
        WHERE p.id=25""").fetchone()
    if not archived:
        raise ValueError("找不到 #25 原价值加质量研究")
    request, evidence = map(json.loads, archived)
    program = CrossProgram.model_validate(next(p for p in request["programs"] if p["family"] == "QUALITY"))
    study = evidence["studies"]["QUALITY"]
    holdout = study["holdout"]
    days = [row[0] for row in holdout["curve"]]
    panel = CrossPanel(root, SnapshotStore(root/"market-data-snapshots.db"), days[0], days[-1])
    # Identical eligibility, value ranks, number of positions, sizing and evaluation dates.
    variants = {"原质量合成": "(roe[c]+growth[c])/2", "仅 ROE": "roe[c]",
                "仅营收增长": "growth[c]", "质量与价值交互": "((roe[c]+growth[c])/2)*value[c]"}

    phases = {}
    capital = study["funding"]["amount"]
    if roe_only:
        return quality_roe_study.study(root, panel, days, capital, program.cadence)
    for label, score in variants.items():
        candidate = quality_source(program.code, score)
        with PythonStrategy(candidate, evidence["image"]) as runtime:
            phases[label] = cross_screen.sample(panel, days, program, runtime, capital, aligned=True)
    tracker = quality_attribution.tracker(panel, days, capital)
    executed = cross_daily_execution.evaluate(root, panel, phases, capital, target_aware=True, attribution={"仅 ROE": tracker})
    return dict(start=days[0], end=days[-1], unavailableDates=executed["unavailableDates"],
                attribution=quality_attribution.contrast(tracker, phases["仅 ROE"]),
                arms={label: {k: executed[label][k] for k in ("strategy", "control", "benchmark")}
                      for label in variants})


def run(root, focus, first, end):
    with closing(sqlite3.connect((root/"paper-trading.db").resolve().as_uri()+"?mode=ro", uri=True)) as db:
        if focus == "SIGNALS":
            now = datetime.now(SHANGHAI)
            cutoff = min(now, datetime.fromisoformat(end + "T23:59:59.999999").replace(tzinfo=SHANGHAI))
            result = signal_studies.collect(PaperLab(root/"paper-trading.db", lambda: None).jobs, db, cutoff)
            signal_studies.publish(root, result)
            return result
        if focus == "1":
            data = momentum(db, first, end, root=root)
        elif focus in ("3", "3-FACTORS"):
            data = examine_ridge(db, root, signals_only=focus == "3-FACTORS")
        elif focus == "A06":
            data = reversal(root)
        else:
            data = quality(db, root, roe_only=focus == "QUALITY-ROE")
    data["knownAt"] = datetime.now(SHANGHAI).isoformat()
    save(root / f"existing-strategy-{focus}-study.json", data)
    return data


def summaries(root, day=None):
    signals = {str(r["version"]): r for r in signal_studies.records(signal_studies.latest(root, day))}
    out = []
    names = {"1": "#1 五分钟动量", "3": "#3 Ridge 隔夜选股", "A06": "A06 原版成交归因",
             "QUALITY": "价值＋质量"}
    benchmarks = {"1": "原股票池等权", "3": "原交易池基准", "QUALITY": "沪深300"}
    for key, record in signals.items():
        if key not in names:
            names[key] = f"#{key} {record['title']}"
    for key, title in names.items():
        result = get(root / f"existing-strategy-{key}-study.json")
        study = signals.get(key)
        if not result:
            if study:
                item = study["result"]
                out.append(dict(key=key, title=title, start=item["start"][:10], end=item["end"][:10], arms=[], **{study["kind"]: item}))
            continue
        if key == "A06":
            top = sum(amount for _, amount in result["byCode"][:3])
            out.append(dict(key=key, title=title, start=result.get("start"), end=result.get("end"),
                            fills=result["fills"], net=result["net"],
                            topContribution=top, reconciliation=result["netReconcile"], arms=[],
                            morningExits=result.get("morningExits")))
            continue
        arms = []
        for label, arm in result["arms"].items():
            if key == "QUALITY":
                strategy = arm["strategy"]
                arms.append(dict(label=label, net=strategy["net"], fees=strategy["fees"], fills=strategy["fills"],
                                 control=arm["control"]["net"], benchmark=arm["benchmark"]))
            elif key == "3":
                arms.append(dict(label=label, net=arm["validationReturn"], fees=arm["fees"], fills=arm["fills"],
                                 control=arm["controlReturn"], benchmark=arm["validationBenchmark"]))
            else:
                arms.append(dict(label=label, net=arm["net"], fees=arm["fees"], fills=arm["fills"],
                                 benchmark=result["poolBenchmark"]))
        first = result.get("start") or next(iter(result["arms"].values())).get("firstDay")
        last = result.get("end") or next(iter(result["arms"].values())).get("lastDay")
        summary = dict(key=key, title=title, start=first[:10], end=last[:10], benchmarkLabel=benchmarks[key], arms=arms)
        if key == "1":
            summary["revisions"] = study["result"] if study else None
            summary["observed"] = result.get("observed")
        elif key == "3":
            summary["horizons"] = study["result"] if study else None
            summary["matchedSample"] = result.get("matchedSample")
            ranking = get(root / "existing-strategy-3-FACTORS-study.json", {})
            summary["rankEvidence"] = ranking.get("rankEvidence") or result.get("rankEvidence")
        elif key == "QUALITY" and result.get("attribution"):
            detail = result["attribution"]
            matched = result["arms"]["仅 ROE"]
            summary["qualityAttribution"] = dict(decisions=detail["decisions"], leverage=detail["leverageStatus"],
                                                unallocated=detail["residual"],
                                                unverifiedActions=[matched[side]["unresolvedActionDays"] for side in ("strategy", "control")],
                                                **{k: v if k != "industries" else v[:6] for k, v in detail["groups"].items()
                                                   if k != "stocks"})
            roe = get(root / "existing-strategy-QUALITY-ROE-study.json", {})
            if roe:
                summary["roeVariants"] = {**roe, "results": {mode: {label: {k: row[k] for k in (
                    "net", "fees", "fills", "meanExposure", "unresolvedActionDays", "holdingsAudit") if k in row} for label, row in rows.items()}
                    for mode, rows in roe["results"].items()}}
        out.append(summary)
    return out


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("focus", choices=("1", "3", "3-FACTORS", "A06", "QUALITY", "QUALITY-ROE", "SIGNALS"))
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--first", default="2026-11-25")
    parser.add_argument("--end")
    args = parser.parse_args()
    end = args.end or (str(datetime.now(SHANGHAI).date()) if args.focus == "SIGNALS" else "2026-12-03")
    print(json.dumps(run(args.data_dir, args.focus, args.first, end), ensure_ascii=False, allow_nan=False))
