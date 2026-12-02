"""Validate released strategy implementations before running their books."""

from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import json


@lru_cache(maxsize=1)
def verify():
    path = Path(__file__).parent
    manifest = json.loads((path / "digests.json").read_bytes())
    for name, digest in manifest.items():
        if sha256((path / name).read_bytes()).hexdigest() != digest:
            raise ValueError("策略版本内容与登记摘要不一致，请发布独立的新版本")
    return sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()


@lru_cache(maxsize=1)
def verify_v2():
    path = Path(__file__).parent
    manifest = json.loads((path / "v2.json").read_bytes())
    for name, digest in manifest.items():
        if sha256((path.parent / name).read_bytes()).hexdigest() != digest:
            raise ValueError("独立策略版本内容发生变化")
    return sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
