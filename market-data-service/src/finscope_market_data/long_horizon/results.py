"""Seal a compact report last, after its price digests, orders and daily accounts are durable."""
from datetime import datetime
import gzip
import json
from pathlib import Path

from ..paper import cross_experiment_archive as sealed
from .archive import FOLDER, ZONE, canonical, fingerprint, publish
from .protocol import END, FIRST_SIGNAL, VERSION

NOTICE_REVIEW = "notice-review-v1"


def identity(through, *, reviewed=False):
    key = dict(version=VERSION, firstSignal=FIRST_SIGNAL, through=str(through))
    if reviewed:
        key["review"] = NOTICE_REVIEW
    return key


def location(root, through, *, reviewed=False):
    path = Path(root) / FOLDER / "results" / VERSION / str(through)
    return path / NOTICE_REVIEW if reviewed else path


def save(root, through, report, sources, portfolios, *, reviewed=False):
    target = location(root, through, reviewed=reviewed)
    if reviewed != ("supplement" in report):
        raise ValueError("原报告与事后诊断须分开封存")
    if (report["coverage"]["inputDigest"] != fingerprint(canonical(sources))
            or report["dates"][-1] != str(through) or report["dates"][0] != FIRST_SIGNAL):
        raise ValueError("研究资料指纹或期间不符")
    evidence = dict(sources=sources, portfolios={})
    for key, group in portfolios.items():
        evidence["portfolios"][key] = [
            dict(capital=p.capital, case=p.case, peer=p.peer, curve=p.account.curve, orders=p.account.events,
                 contributions=p.account.contributions, selections=p.selections) for p in group]
    data = gzip.compress(canonical(evidence), compresslevel=6, mtime=0)
    proof = fingerprint(data)
    publish(target / (proof + ".json.gz"), data)
    return sealed.publish(target / "report.json", identity(through, reviewed=reviewed), datetime.now(ZONE),
                          dict(study=report, proof=proof))


def read(root, through=END, *, with_evidence=False, reviewed=False):
    target = location(root, through, reviewed=reviewed)
    path = target / "report.json"
    if not path.exists() and not path.is_symlink():
        return None
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 4 * 1024**2:
            raise ValueError("无效研究文件")
        record = sealed.read(path, identity(through, reviewed=reviewed))
        result = record["result"]
        study, proof = result["study"], result["proof"]
        if (study["version"] != VERSION or study["dates"][-1] != str(through)
                or reviewed != ("supplement" in study)
                or len(proof) != 64 or set(proof) - set("0123456789abcdef")):
            raise ValueError("研究版本或证据摘要无效")
        ledger = target / (proof + ".json.gz")
        if ledger.is_symlink() or not ledger.is_file() or ledger.stat().st_size > 64 * 1024**2:
            raise ValueError("研究账本缺失或无效")
        raw = ledger.read_bytes()
        if fingerprint(raw) != proof:
            raise ValueError("账本校验失败")
        output = dict(study=study, createdAt=record["createdAt"], digest=record["digest"], proof=proof)
        if with_evidence:
            output["evidence"] = json.loads(gzip.decompress(raw))
        return output
    except (OSError, ValueError, TypeError, IndexError, KeyError, EOFError) as error:
        raise ValueError("长周期研究档案未通过核验，已停止展示") from error
