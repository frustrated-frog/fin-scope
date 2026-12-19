"""Write-once research artifacts, separate from account state and job registration."""

import json
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from .alpha_daily import get


def digest(content):
    raw = json.dumps(content, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
    return sha256(raw.encode()).hexdigest()


def read(path, identity):
    saved = get(path)
    if saved is None and not path.exists():
        return None
    if (
        not isinstance(saved, dict)
        or saved.get("identity") != identity
        or saved.get("digest") != digest({k: v for k, v in saved.items() if k != "digest"})
    ):
        raise ValueError("独立研究档案与原始输入或校验摘要不符")
    return saved


def publish(path, identity, created, result):
    """Exactly one complete file wins even if several local readers initiate the same experiment."""
    path.parent.mkdir(parents=True, exist_ok=True)
    material = {"identity": identity, "createdAt": created.isoformat(), "result": result}
    with NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as tmp:
        try:
            json.dump({**material, "digest": digest(material)}, tmp, ensure_ascii=False, allow_nan=False)
            tmp.flush()
            try:
                path.hardlink_to(tmp.name)
            except FileExistsError:
                existing = read(path, identity)
                if not existing or digest(existing["result"]) != digest(result):
                    raise ValueError("重复复验结果与已冻结档案不一致，保留原档") from None
                return existing
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    return read(path, identity)
