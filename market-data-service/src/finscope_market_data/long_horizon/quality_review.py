"""Additional cash entitlements discovered on the new paths only. Preserve the original study."""
import gzip
import json

from . import cash_notices, protocol, quality_archive, replay, starts
from .quality_scores import ORIGINAL, RULES

NOTICES = (
    cash_notices.Notice("000685", "中山公用", "2025-01-08", "2025-01-14", "2025-01-15", None, .35, .3482488,
                        "https://static.cninfo.com.cn/finalpage/2025-01-08/1222258504.PDF"),
    cash_notices.Notice("000958", "电投产融", "2026-10-26", "2026-10-29", "2026-10-30", None, .07, .07,
                        "https://static.cninfo.com.cn/finalpage/2026-10-26/1225619812.PDF"),
)


def check_control(root, baseline, tape):
    """Any difference requires a new paired study. Never silently compare two different treatments."""
    samples = starts.frames(tape)
    columns = {code: i for i, code in enumerate(tape.codes)}
    for row in baseline["launches"]:
        start, end = tape.days.index(row["signal"]), tape.days.index(row["end"])
        metrics, books = starts.launch(tape, samples, columns, start, end)
        raw = quality_archive.proof_bytes(starts.folder(root, protocol.END), row["proof"])
        control = json.loads(gzip.decompress(raw))[ORIGINAL]
        if metrics[ORIGINAL] != row["accounts"][ORIGINAL] or books[ORIGINAL] != control:
            raise ValueError("新增分红改变了原组合，需要另外建立配对对照")


def comparison(initial, corrected):
    if (initial["signals"] != corrected["signals"] or initial["curves"][ORIGINAL] != corrected["curves"][ORIGINAL]
            or len(initial["launches"]) != len(corrected["launches"])):
        raise ValueError("核对分红不得更改信号、起点或原组合净值")
    affected = before = after = 0
    for old, new in zip(initial["launches"], corrected["launches"], strict=True):
        for rule in RULES:
            for case in replay.CASES:
                a, b = old["accounts"][rule][case], new["accounts"][rule][case]
                affected += int(a["net"] != b["net"])
                before += int(a["pending"] > 0)
                after += int(b["pending"] > 0)
    raw = {row["kind"]: {k: row["accounts"][k]["base"]["net"] for k in RULES}
           for row in initial["launches"][:2]}
    return dict(original=initial["digest"], notices=[vars(n).copy() for n in NOTICES], before=raw,
                changed=affected, pendingBefore=before, pendingAfter=after)


def public(root, baseline, dates, initial):
    reviewed = quality_archive.read(root, baseline, dates, revision=initial["digest"])
    if not reviewed:
        return initial
    if (initial["inputDigest"] != reviewed["inputDigest"]
            or reviewed["cashReview"] != comparison(initial, reviewed)):
        raise ValueError("财报及分红对照不能与初始结果互证")
    return reviewed
