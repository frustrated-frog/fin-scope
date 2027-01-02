"""Pin the exact ordered research inputs for each daily flow strategy, including missing observations."""
import json
import re
from hashlib import sha256

from .alpha_daily import save

FORMAT = "FLOW_FRAMES_V1"


def fingerprint(payload):
    return sha256(json.dumps(payload, ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def freeze(selection, mechanism, frames, *, openings, panel):
    from ..research_panel import stock_key

    codes = {stock_key(c) for frame in frames.values() for c in frame}
    prices = {c: {d: bar for d, bar in panel.prices.get(c, {}).items() if d in frames} for c in sorted(codes)}
    payload = {"format": FORMAT, "mechanism": mechanism, "frames": frames, "prices": prices, "openings": openings}
    digest = fingerprint(payload)
    folder = selection.root / "strategy-trials" / "flow-frames"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (digest + ".json")
    if not path.exists():
        save(path, payload)
    if sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError("资金流逐日输入快照校验失败")
    return {"format": FORMAT, "digest": digest}


def restore(selection, mechanism, days, parent, panel):
    ref = parent["validation"]["flowSnapshot"]
    digest = ref.get("digest", "")
    if ref.get("format") != FORMAT or not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("资金流快照编号无效")
    path = selection.root / "strategy-trials" / "flow-frames" / (digest + ".json")
    if not path.is_file():
        raise ValueError("缺少原研究资金流快照，停止复验")
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError("原研究资金流快照内容发生变化")
    payload = json.loads(raw)
    frames = payload["frames"]
    sessions = parent["selection"]["sessions"]
    if (payload["format"] != FORMAT or payload["mechanism"] != mechanism or list(frames) != list(days)
            or set(frames) != set(sessions)):
        raise ValueError("资金流快照与原研究机制或日期不一致")
    for day, frame in frames.items():
        session = sessions[day]
        if not frame or list(frame) != session["ready"] or session["candidates"] != session["ready"]:
            raise ValueError(f"{day} 资金流快照与原研究初筛顺序不一致")
        selection.sessions[day] = {k: v for k, v in session.items() if k not in ("allocations", "weights", "control")}
    for code, bars in payload["prices"].items():
        panel.prices[code] = {d: tuple(bar) if bar else None for d, bar in bars.items()}
    return frames, payload["openings"]


def legacy_openings(root, days, recorded):
    """Prefer dated raw packages that existed when the legacy study was registered, never inferred prices."""
    from datetime import datetime

    from .cross_execution import valid_open

    cutoff = datetime.fromisoformat(recorded).timestamp()
    result = {}
    for path in sorted((root / "alpha-raw-open").glob("??????-????-??-??-????-??-??.json")):
        if path.name[7:17] > days[-1] or path.name[18:28] < days[0] or path.stat().st_mtime > cutoff:
            continue
        code = path.name[:6]
        for day, data in json.loads(path.read_bytes()).items():
            if day in days and valid_open(data.get("first") or {}):
                result.setdefault(day, {}).setdefault(code, data["first"])
    return result


def check_review(saved, current, *, legacy):
    """Revised adjusted-price diagnostics never override fills, marks, timing or P&L."""
    if saved == current:
        return []
    if not legacy:
        raise ValueError("原主策略交易归因未复现")
    differences = observation_differences(saved, current)
    for change in differences:
        if any(abs(x - y) > 1e-6 for x, y in zip(change["original"], change["replay"]) if x != y):
            raise ValueError("事后复权价格变化超出旧档案复核范围")
    return differences


def observation_differences(saved, current):
    """Locate numeric price observations for reconstruction. This is not an acceptance check."""
    from math import isfinite

    differences = []
    for field in saved.keys() | current.keys():
        if field not in ("trades", "switches"):
            if field not in saved or field not in current or saved[field] != current[field]:
                raise ValueError("原主策略交易归因未复现")
            continue
        names = ("afterExit", "entryChange") if field == "trades" else ("bought", "held", "missed")
        for i, (before, after) in enumerate(zip(saved[field], current[field], strict=True)):
            if before == after:
                continue
            for key in before.keys() | after.keys():
                if key in before and key in after and before[key] == after[key]:
                    continue
                if key not in names or key not in before or key not in after:
                    raise ValueError("原主策略交易归因未复现")
                for x, y in zip(before[key], after[key], strict=True):
                    if x != y and (not all(type(v) in (float, int) and isfinite(v) for v in (x, y))):
                        raise ValueError("事后复权价格变化超出旧档案复核范围")
                differences.append({"section": field, "index": i, "field": key,
                                    "original": before[key], "replay": after[key]})
    return differences
